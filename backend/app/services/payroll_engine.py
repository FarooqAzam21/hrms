import calendar
from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (AttendanceRecord, Employee, EmployeeTaxAdjustment, LeaveRequest, LeaveType,
                        Branch, Department, MinimumWageRule, OvertimeRecord, PayComponent, PayrollCalendar, PayrollItem,
                        PayrollLoan, PayrollPeriod, PayrollRun, PayrollVariable, Reimbursement,
                        SalaryAssignment, SalaryAssignmentLine, StatutoryRule, TaxConfiguration,
                        TaxSlab, PayStructureLine)
from app.schemas.payroll import RunPreviewRequest
from app.services.payroll import component_amount, money
from app.services.payroll import gross_to_net, projected_period_tax, prorated_monthly_amount, statutory_contribution


class PayrollConfigurationError(ValueError):
    pass


def _inside(start: date, end: date | None, target: date) -> bool:
    return start <= target and (end is None or end >= target)


def _period_tax_year(day: date) -> int:
    return day.year + (1 if day.month >= 7 else 0)


def _tax_year_window(tax_year: int) -> tuple[date, date]:
    return date(tax_year - 1, 7, 1), date(tax_year, 6, 30)


def _period_day_count(start: date, end: date, basis: str) -> Decimal:
    if basis == "thirty_day":
        return Decimal(min((end - start).days + 1, 30))
    if basis == "working_days":
        return Decimal(sum(1 for i in range((end - start).days + 1) if (start + timedelta(days=i)).weekday() < 5))
    return Decimal((end - start).days + 1)


def _service_day_count(start: date, end: date, period_start: date, period_end: date, basis: str) -> Decimal:
    if end < start:
        return Decimal("0")
    if basis == "thirty_day":
        period_calendar_days = Decimal((period_end - period_start).days + 1)
        service_calendar_days = Decimal((end - start).days + 1)
        return service_calendar_days * Decimal("30") / period_calendar_days
    return _period_day_count(start, end, basis)


async def build_payroll_preview(db: AsyncSession, organization_id: UUID, payload: RunPreviewRequest) -> dict:
    period = await db.scalar(select(PayrollPeriod).where(
        PayrollPeriod.id == payload.period_id, PayrollPeriod.organization_id == organization_id).with_for_update())
    if not period:
        raise PayrollConfigurationError("Payroll period was not found in the active organization")
    if period.status != "open":
        raise PayrollConfigurationError("Only an open payroll period can be previewed")
    if _period_tax_year(period.period_start) != _period_tax_year(period.period_end):
        raise PayrollConfigurationError("A payroll period cannot span Pakistan income tax years")
    calendar_row = await db.scalar(select(PayrollCalendar).where(
        PayrollCalendar.id == period.calendar_id, PayrollCalendar.organization_id == organization_id))
    if not calendar_row:
        raise PayrollConfigurationError("Payroll calendar is missing")
    tax_year = _period_tax_year(period.period_end)
    config = await db.scalar(select(TaxConfiguration).where(
        TaxConfiguration.organization_id == organization_id,
        TaxConfiguration.tax_year == tax_year,
        TaxConfiguration.effective_from <= period.period_end,
        TaxConfiguration.effective_until >= period.period_start))
    if not config:
        raise PayrollConfigurationError(f"Tax configuration for Pakistan tax year {tax_year} must be configured first")
    slabs = list((await db.scalars(select(TaxSlab).where(TaxSlab.configuration_id == config.id).order_by(TaxSlab.position))).all())
    if not slabs:
        raise PayrollConfigurationError("The applicable tax configuration has no slabs")

    emp_query = select(Employee).where(Employee.organization_id == organization_id,
                                       Employee.joining_date <= period.period_end,
                                       Employee.archived_at.is_(None))
    if payload.employee_ids is not None:
        if not payload.employee_ids:
            employees = []
        else:
            emp_query = emp_query.where(Employee.id.in_(payload.employee_ids))
            employees = list((await db.scalars(emp_query.order_by(Employee.employee_number))).all())
            if len({e.id for e in employees}) != len(set(payload.employee_ids)):
                raise PayrollConfigurationError("One or more selected employees are outside the active organization")
    else:
        employees = list((await db.scalars(emp_query.order_by(Employee.employee_number))).all())
    departments = {str(row.id): row.name for row in (await db.scalars(select(Department).where(
        Department.organization_id == organization_id))).all()}
    branches = {str(row.id): row.name for row in (await db.scalars(select(Branch).where(
        Branch.organization_id == organization_id))).all()}
    excluded = set(payload.excluded_employee_ids)
    employees = [employee for employee in employees if employee.id not in excluded]
    warnings: list[str] = []
    results: list[dict] = []
    total_gross = total_net = total_employer_cost = Decimal("0")
    period_days = _period_day_count(period.period_start, period.period_end, calendar_row.proration_basis)
    if period_days <= 0:
        raise PayrollConfigurationError("Payroll period has no payable days under its proration policy")

    for employee in employees:
        assignments = list((await db.scalars(select(SalaryAssignment).where(
            SalaryAssignment.organization_id == organization_id,
            SalaryAssignment.employee_id == employee.id,
            SalaryAssignment.effective_from <= period.period_end,
            (SalaryAssignment.effective_until.is_(None) | (SalaryAssignment.effective_until >= period.period_start)),
        ).order_by(SalaryAssignment.effective_from.desc()))).all())
        if not assignments:
            warnings.append(f"{employee.employee_number}: no effective salary assignment; excluded")
            continue
        assignments = list(reversed(assignments))
        assignment_segments = []
        previous_end = None
        for row in assignments:
            active_start = max(period.period_start, employee.joining_date, row.effective_from)
            active_end = min(period.period_end, row.effective_until or period.period_end)
            if active_end < active_start:
                continue
            if previous_end is not None and active_start <= previous_end:
                raise PayrollConfigurationError(f"Employee {employee.employee_number} has overlapping salary assignments")
            days = _service_day_count(active_start, active_end, period.period_start, period.period_end,
                                      calendar_row.proration_basis)
            if days > 0:
                assignment_segments.append((row, active_start, active_end, days))
                previous_end = active_end
        if not assignment_segments:
            continue
        provinces = {row.province for row, _, _, _ in assignment_segments}
        if len(provinces) > 1:
            raise PayrollConfigurationError(
                f"Employee {employee.employee_number} changes province within the payroll period; split this period before processing")
        assignment = assignment_segments[-1][0]
        employment_days = sum((days for _, _, _, days in assignment_segments), Decimal("0"))
        base_month = money(sum((prorated_monthly_amount(row.basic_salary, days, period_days)
                                for row, _, _, days in assignment_segments), Decimal("0")))
        if base_month <= 0:
            continue

        calc_lines: list[tuple[object, object, Decimal, Decimal]] = []
        for segment, segment_start, segment_end, segment_days in assignment_segments:
            structure_lines = list((await db.execute(select(PayStructureLine, PayComponent).join(
                PayComponent, PayComponent.id == PayStructureLine.component_id).where(
                    PayStructureLine.structure_id == segment.structure_id,
                    PayComponent.organization_id == organization_id,
                    PayComponent.is_active.is_(True),
                    PayComponent.effective_from <= segment_end,
                    (PayComponent.effective_until.is_(None) | (PayComponent.effective_until >= segment_start)),
                ))).all())
            assignment_lines = list((await db.execute(select(SalaryAssignmentLine, PayComponent).join(
                PayComponent, PayComponent.id == SalaryAssignmentLine.component_id).where(
                    SalaryAssignmentLine.assignment_id == segment.id,
                    PayComponent.organization_id == organization_id,
                ))).all())
            line_by_component = {line.component_id: line for line, _ in assignment_lines}
            seen: set[UUID] = set()
            for structure_line, component in structure_lines:
                line = line_by_component.get(component.id, structure_line)
                overlap_start = max(segment_start, component.effective_from)
                overlap_end = min(segment_end, component.effective_until or segment_end)
                component_days = _service_day_count(overlap_start, overlap_end, period.period_start,
                                                     period.period_end, calendar_row.proration_basis)
                if component_days > 0:
                    calc_lines.append((line, component, prorated_monthly_amount(segment.basic_salary,
                                     component_days, period_days), component_days / period_days))
                seen.add(component.id)
            for line, component in assignment_lines:
                overlap_start = max(segment_start, component.effective_from)
                overlap_end = min(segment_end, component.effective_until or segment_end)
                component_days = _service_day_count(overlap_start, overlap_end, period.period_start,
                                                     period.period_end, calendar_row.proration_basis)
                if component.id not in seen and component.is_active and component_days > 0:
                    calc_lines.append((line, component, prorated_monthly_amount(segment.basic_salary,
                                     component_days, period_days), component_days / period_days))

        unpaid_leave_days = Decimal("0")
        unpaid_requests = list((await db.execute(select(LeaveRequest, LeaveType).join(
            LeaveType, LeaveType.id == LeaveRequest.leave_type_id).where(
                LeaveRequest.organization_id == organization_id,
                LeaveRequest.employee_id == employee.id,
                LeaveRequest.status == "approved",
                LeaveType.paid.is_(False),
                LeaveRequest.start_date <= period.period_end,
                LeaveRequest.end_date >= period.period_start,
            ))).all())
        for leave, _leave_type in unpaid_requests:
            overlap_start = max(period.period_start, leave.start_date)
            overlap_end = min(period.period_end, leave.end_date)
            full_days = Decimal((leave.end_date - leave.start_date).days + 1)
            overlap_days = Decimal((overlap_end - overlap_start).days + 1)
            unpaid_leave_days += Decimal(leave.requested_days) * overlap_days / full_days
        if calendar_row.proration_basis == "thirty_day":
            leave_denominator = Decimal("30")
        elif calendar_row.proration_basis == "working_days":
            leave_denominator = period_days
        else:
            leave_denominator = Decimal((period.period_end - period.period_start).days + 1)
        daily_salary = base_month / period_days
        unpaid_deduction = money(min(base_month, daily_salary * unpaid_leave_days))
        absent_rows = list((await db.scalars(select(AttendanceRecord.work_date).where(
            AttendanceRecord.organization_id == organization_id, AttendanceRecord.employee_id == employee.id,
            AttendanceRecord.work_date >= period.period_start, AttendanceRecord.work_date <= period.period_end,
            AttendanceRecord.status == "absent"))).all())
        absent_uncovered_dates = [work_date for work_date in absent_rows if not any(
            leave.start_date <= work_date <= leave.end_date for leave, _ in unpaid_requests)]
        absent_days = len(absent_uncovered_dates)
        attendance_unpaid_days = Decimal(absent_days)
        attendance_deduction = money(min(base_month - unpaid_deduction,
            daily_salary * attendance_unpaid_days))

        overtime_minutes = int(await db.scalar(select(__import__("sqlalchemy").func.coalesce(
            __import__("sqlalchemy").func.sum(OvertimeRecord.duration_minutes), 0)).where(
                OvertimeRecord.organization_id == organization_id,
                OvertimeRecord.employee_id == employee.id,
                OvertimeRecord.status == "approved",
                OvertimeRecord.work_date >= period.period_start,
                OvertimeRecord.work_date <= period.period_end)) or 0)
        variables = {"basic_salary": base_month, "gross_earnings": base_month,
                     "overtime_minutes": Decimal(overtime_minutes), "period_days": period_days,
                     "calendar_days": Decimal((period.period_end - period.period_start).days + 1),
                     "working_days": period_days, "hourly_rate": base_month / period_days / Decimal("8")}
        earned_basic = money(base_month)
        earning_lines: list[dict] = [{"code": "BASIC", "name": "Basic salary", "amount": earned_basic,
                                      "taxable": True, "statutory_wage": True, "kind": "earning"}]
        deductions: list[dict] = []
        employer_contributions: list[dict] = []
        gross = earned_basic
        taxable = earned_basic
        statutory_wage = earned_basic
        for line, component, segment_basic, component_factor in calc_lines:
            try:
                component_value = Decimal(line.amount) * component_factor if component.calculation_type == "fixed" else line.amount
                component_variables = {**variables, "basic_salary": segment_basic,
                    "gross_earnings": gross, "hourly_rate": segment_basic / period_days / Decimal("8"),
                    "overtime_minutes": Decimal(overtime_minutes) * component_factor}
                amount = component_amount(calculation_type=component.calculation_type, amount=component_value,
                                          rate=line.rate, formula=line.formula,
                                          variables=component_variables)
            except (ValueError, ArithmeticError) as exc:
                raise PayrollConfigurationError(
                    f"Invalid salary component {component.code} for employee {employee.employee_number}: {exc}") from exc
            entry = {"code": component.code, "name": component.name, "amount": amount,
                     "taxable": component.taxable, "statutory_wage": component.statutory_wage,
                     "kind": component.component_type, "component_id": str(component.id),
                     "calculation_type": component.calculation_type, "input_amount": line.amount,
                     "rate": line.rate, "formula": line.formula,
                     "component_effective_from": component.effective_from,
                     "component_effective_until": component.effective_until}
            if component.component_type == "earning":
                earning_lines.append(entry)
                if component.included_in_gross:
                    gross += amount
                if component.taxable:
                    taxable += amount
                if component.statutory_wage:
                    statutory_wage += amount
            elif component.component_type == "deduction":
                deductions.append(entry)
            elif component.component_type == "employer_contribution":
                employer_contributions.append(entry)
            else:
                raise PayrollConfigurationError(f"Unknown component type {component.component_type}")

        variable_records = list((await db.scalars(select(PayrollVariable).where(
            PayrollVariable.organization_id == organization_id,
            PayrollVariable.period_id == period.id,
            PayrollVariable.employee_id == employee.id,
            PayrollVariable.status == "approved", PayrollVariable.run_id.is_(None)))) .all())
        variable_ids: list[str] = []
        for variable in variable_records:
            component = await db.scalar(select(PayComponent).where(
                PayComponent.id == variable.component_id, PayComponent.organization_id == organization_id))
            if not component or component.component_type not in {"earning", "deduction"}:
                continue
            entry = {"code": component.code, "name": component.name, "amount": money(variable.amount),
                     "taxable": component.taxable, "statutory_wage": component.statutory_wage,
                     "kind": component.component_type, "variable_id": str(variable.id),
                     "component_id": str(component.id), "reason": variable.reason}
            (earning_lines if component.component_type == "earning" else deductions).append(entry)
            if component.component_type == "earning" and component.included_in_gross:
                gross += entry["amount"]
                if component.taxable:
                    taxable += entry["amount"]
                if component.statutory_wage:
                    statutory_wage += entry["amount"]
            variable_ids.append(str(variable.id))

        unpaid_total = unpaid_deduction + attendance_deduction
        taxable = money(max(Decimal("0"), taxable - unpaid_total))
        statutory_wage = money(max(Decimal("0"), statutory_wage - unpaid_total))
        ytd_start, ytd_end = _tax_year_window(tax_year)
        ytd_rows = list((await db.execute(select(PayrollItem.taxable_income, PayrollItem.income_tax)
            .join(PayrollRun, PayrollRun.id == PayrollItem.run_id)
            .join(PayrollPeriod, PayrollPeriod.id == PayrollRun.period_id)
            .where(PayrollItem.organization_id == organization_id, PayrollItem.employee_id == employee.id,
                   PayrollRun.status.in_(["finalized", "paid"]), PayrollPeriod.period_end >= ytd_start,
                   PayrollPeriod.period_end < period.period_start))).all())
        ytd_taxable = sum((Decimal(row.taxable_income) for row in ytd_rows), Decimal("0"))
        ytd_tax = sum((Decimal(row.income_tax) for row in ytd_rows), Decimal("0"))
        adjustments = list((await db.scalars(select(EmployeeTaxAdjustment).where(
            EmployeeTaxAdjustment.organization_id == organization_id,
            EmployeeTaxAdjustment.employee_id == employee.id,
            EmployeeTaxAdjustment.tax_year == tax_year,
            EmployeeTaxAdjustment.effective_on < period.period_start))).all())
        ytd_taxable += sum((a.amount for a in adjustments if a.adjustment_type == "prior_taxable_income"), Decimal("0"))
        ytd_tax += sum((a.amount for a in adjustments
                        if a.adjustment_type in {"prior_tax_paid", "extra_withholding"}), Decimal("0"))
        tax_credits = sum((a.amount for a in adjustments if a.adjustment_type == "tax_credit"), Decimal("0"))
        if calendar_row.period_type == "monthly":
            periods_remaining = max(1, (ytd_end.year - period.period_end.year) * 12
                                    + ytd_end.month - period.period_end.month + 1)
        else:
            period_length = max(1, (period.period_end - period.period_start).days + 1)
            year_days_remaining = max(1, (ytd_end - period.period_start).days + 1)
            periods_remaining = max(1, (year_days_remaining + period_length - 1) // period_length)
        annual_projected, income_tax = projected_period_tax(
            current_taxable=taxable, ytd_taxable=ytd_taxable, ytd_tax_paid=ytd_tax,
            periods_remaining=periods_remaining,
            slabs=[{"lower_bound": s.lower_bound, "upper_bound": s.upper_bound,
                    "base_tax": s.base_tax, "marginal_rate": s.marginal_rate} for s in slabs],
            tax_credits=tax_credits,
            surcharge_threshold=config.surcharge_threshold, surcharge_rate=config.surcharge_rate)
        if config.verification_status != "verified":
            warnings.append(f"{employee.employee_number}: federal tax configuration is awaiting legal verification")

        statutory_rules = list((await db.scalars(select(StatutoryRule).where(
            StatutoryRule.organization_id == organization_id,
            StatutoryRule.effective_from <= period.period_end,
            (StatutoryRule.effective_until.is_(None) | (StatutoryRule.effective_until >= period.period_end)),
            ((StatutoryRule.province.is_(None)) | (StatutoryRule.province == assignment.province)),
            ((StatutoryRule.employee_class == "all") | (StatutoryRule.employee_class == employee.employment_type)),
        ))).all())
        chosen_rules = []
        for scheme in {rule.scheme for rule in statutory_rules}:
            candidates = [rule for rule in statutory_rules if rule.scheme == scheme]
            specific = [rule for rule in candidates if rule.employee_class == employee.employment_type]
            applicable = specific if specific else [rule for rule in candidates if rule.employee_class == "all"]
            if len(applicable) > 1:
                raise PayrollConfigurationError(
                    f"Overlapping {scheme} configurations apply to employee {employee.employee_number}")
            chosen_rules.extend(applicable)
        statutory_rules = chosen_rules
        statutory_employee = Decimal("0")
        statutory_employer = Decimal("0")
        statutory_detail: list[dict] = []
        for rule in statutory_rules:
            if rule.eligibility.get("eligible") is False:
                continue
            types = rule.eligibility.get("employment_types")
            if types and employee.employment_type not in types:
                continue
            if rule.verification_status != "verified":
                warnings.append(f"{employee.employee_number}: {rule.scheme} rule is awaiting legal verification")
            basis_value = {
                "statutory_wage": statutory_wage,
                "basic_salary": base_month,
                "gross_earnings": gross,
            }[rule.calculation_basis]
            contribution = statutory_contribution(wage=basis_value, floor=rule.wage_floor,
                ceiling=rule.wage_ceiling, employer_rate=rule.employer_rate,
                employee_rate=rule.employee_rate)
            base, er, ee = contribution["wage_base"], contribution["employer"], contribution["employee"]
            statutory_employer += er
            statutory_employee += ee
            statutory_detail.append({"rule_id": str(rule.id), "scheme": rule.scheme,
                                     "jurisdiction": rule.jurisdiction, "calculation_basis": rule.calculation_basis,
                                     "province": rule.province,
                                     "wage_base": base, "employer": er, "employee": ee,
                                     "verification_status": rule.verification_status,
                                     "employer_rate": rule.employer_rate, "employee_rate": rule.employee_rate,
                                     "wage_floor": rule.wage_floor, "wage_ceiling": rule.wage_ceiling,
                                     "effective_from": rule.effective_from, "effective_until": rule.effective_until,
                                     "eligibility": rule.eligibility, "source_url": rule.source_url,
                                     "source_reference": rule.source_reference})

        wage_rules = list((await db.scalars(select(MinimumWageRule).where(
            MinimumWageRule.organization_id == organization_id,
            MinimumWageRule.province == assignment.province,
            ((MinimumWageRule.employee_class == "all") | (MinimumWageRule.employee_class == employee.employment_type)),
            MinimumWageRule.effective_from <= period.period_end,
            (MinimumWageRule.effective_until.is_(None) | (MinimumWageRule.effective_until >= period.period_end)),
        ))).all())
        specific_wage_rules = [rule for rule in wage_rules if rule.employee_class == employee.employment_type]
        wage_rules = specific_wage_rules or [rule for rule in wage_rules if rule.employee_class == "all"]
        if len(wage_rules) > 1:
            raise PayrollConfigurationError(
                f"Overlapping minimum wage rules apply to employee {employee.employee_number}")
        minimum_wage_detail = []
        for rule in wage_rules:
            if rule.verification_status != "verified":
                warnings.append(f"{employee.employee_number}: minimum wage rule is awaiting legal verification")
                minimum_wage_detail.append({"province": rule.province, "employee_class": rule.employee_class,
                    "wage_basis": rule.wage_basis, "amount": rule.amount, "assumed_workdays": rule.assumed_workdays,
                    "effective_from": rule.effective_from, "effective_until": rule.effective_until,
                    "source_url": rule.source_url, "source_reference": rule.source_reference,
                    "verification_status": rule.verification_status})
            else:
                if rule.wage_basis == "monthly":
                    applicable_minimum = prorated_monthly_amount(rule.amount, employment_days, period_days)
                else:
                    if rule.assumed_workdays is None:
                        warnings.append(f"{employee.employee_number}: {assignment.province} daily minimum wage has no configured workday basis")
                        continue
                    applicable_minimum = money(rule.amount * min(employment_days, Decimal(rule.assumed_workdays)))
                minimum_wage_detail.append({"province": rule.province, "employee_class": rule.employee_class,
                    "wage_basis": rule.wage_basis, "amount": rule.amount,
                    "applicable_minimum": applicable_minimum, "statutory_wage": statutory_wage,
                    "assumed_workdays": rule.assumed_workdays, "effective_from": rule.effective_from,
                    "effective_until": rule.effective_until, "source_url": rule.source_url,
                    "source_reference": rule.source_reference,
                    "verification_status": rule.verification_status})
                if statutory_wage < applicable_minimum:
                    warnings.append(f"{employee.employee_number}: statutory wage base is below configured {assignment.province} minimum wage")

        loans = list((await db.scalars(select(PayrollLoan).where(
            PayrollLoan.organization_id == organization_id, PayrollLoan.employee_id == employee.id,
            PayrollLoan.status == "active", PayrollLoan.starts_on <= period.period_end,
            PayrollLoan.remaining_balance > 0).with_for_update())).all())
        loan_lines = []
        for loan in loans:
            due = money(min(Decimal(loan.installment_amount), Decimal(loan.remaining_balance)))
            loan_lines.append({"loan_id": str(loan.id), "amount": due, "loan_type": loan.loan_type})
        other_deductions = sum((Decimal(x["amount"]) for x in deductions), Decimal("0")) + sum((x["amount"] for x in loan_lines), Decimal("0")) + unpaid_deduction + attendance_deduction
        if unpaid_deduction:
            deductions.append({"code": "UNPAID_LEAVE", "name": "Unpaid leave", "amount": unpaid_deduction,
                               "taxable": False, "statutory_wage": False, "kind": "deduction"})
        if attendance_deduction:
            deductions.append({"code": "ATTENDANCE_ABSENCE", "name": "Recorded unpaid absence", "amount": attendance_deduction,
                               "taxable": False, "statutory_wage": False, "kind": "deduction"})
        reimbursements = list((await db.scalars(select(Reimbursement).where(
            Reimbursement.organization_id == organization_id, Reimbursement.employee_id == employee.id,
            Reimbursement.status == "approved", Reimbursement.paid_run_id.is_(None),
            Reimbursement.incurred_on >= period.period_start, Reimbursement.incurred_on <= period.period_end))).all())
        reimbursement_total = sum((money(r.amount) for r in reimbursements), Decimal("0"))
        employee_statutory = sum((Decimal(item["employee"]) for item in statutory_detail), Decimal("0"))
        employer_component_cost = sum((x["amount"] for x in employer_contributions), Decimal("0"))
        financials = gross_to_net(gross=gross, income_tax=income_tax,
            employee_statutory=employee_statutory, other_deductions=other_deductions,
            reimbursements=reimbursement_total, employer_statutory=statutory_employer,
            employer_components=employer_component_cost)
        total_deductions = financials["total_deductions"]
        net = financials["net_pay"]
        employer_cost = financials["employer_cost"]
        if net < 0:
            raise PayrollConfigurationError(
                f"Employee {employee.employee_number} has deductions exceeding gross pay and reimbursements")
        lines = earning_lines + deductions + employer_contributions
        item = {"employee_id": str(employee.id), "employee_number": employee.employee_number,
                "employee_name": f"{employee.first_name} {employee.last_name}", "province": assignment.province,
                "department_id": str(employee.department_id) if employee.department_id else None,
                "department_name": departments.get(str(employee.department_id)) if employee.department_id else None,
                "branch_id": str(assignment.branch_id or employee.branch_id) if (assignment.branch_id or employee.branch_id) else None,
                "branch_name": branches.get(str(assignment.branch_id or employee.branch_id)) if (assignment.branch_id or employee.branch_id) else None,
                "salary_assignment_id": str(assignment.id), "basic_salary": money(base_month),
                "gross_earnings": money(gross), "taxable_income": money(taxable),
                "income_tax": money(income_tax), "tax_year": tax_year,
                "tax_ytd_before": money(ytd_tax), "taxable_ytd_before": money(ytd_taxable),
                "annual_taxable_projection": money(annual_projected), "periods_remaining": periods_remaining,
                "employee_statutory": money(employee_statutory), "employer_statutory": money(statutory_employer),
                "other_deductions": money(other_deductions), "reimbursements": money(reimbursement_total),
                "net_pay": net, "employer_cost": employer_cost, "unpaid_leave_days": unpaid_leave_days,
                "attendance_absent_days": absent_days, "attendance_absence_deduction": attendance_deduction,
                "overtime_minutes": overtime_minutes, "overtime_amount": sum(
                    (Decimal(x["amount"]) for x in earning_lines if x["code"].upper() == "OVERTIME"), Decimal("0")),
                "lines": lines, "statutory_detail": statutory_detail,
                "loan_lines": loan_lines, "loan_ids": [x["loan_id"] for x in loan_lines],
                "reimbursement_ids": [str(r.id) for r in reimbursements], "variable_ids": variable_ids,
                "reimbursement_detail": [{"id": str(r.id), "amount": money(r.amount),
                                           "description": r.description, "incurred_on": r.incurred_on,
                                           "approved_by": str(r.approved_by) if r.approved_by else None}
                                          for r in reimbursements],
                "calculation_policy": {"currency": "PKR", "rounding": calendar_row.rounding_mode,
                                       "proration_basis": calendar_row.proration_basis,
                                       "tax_configuration_id": str(config.id), "tax_year": config.tax_year,
                                       "tax_effective_from": config.effective_from,
                                       "tax_effective_until": config.effective_until,
                                       "tax_credits_before_period": tax_credits,
                                       "tax_slabs": [{"lower_bound": s.lower_bound, "upper_bound": s.upper_bound,
                                                      "base_tax": s.base_tax, "marginal_rate": s.marginal_rate}
                                                     for s in slabs],
                                       "tax_source": config.source_url, "tax_reference": config.source_reference,
                                       "tax_verification_status": config.verification_status},
                "salary_assignment": [{"id": str(row.id), "company_id": str(row.company_id),
                                       "branch_id": str(row.branch_id) if row.branch_id else None,
                                       "structure_id": str(row.structure_id), "province": row.province,
                                       "basic_salary": row.basic_salary, "effective_from": row.effective_from,
                                       "effective_until": row.effective_until, "reason": row.reason,
                                       "active_start": start, "active_end": end, "service_days": days}
                                      for row, start, end, days in assignment_segments],
                "attendance_sources": {"approved_unpaid_leave_days": unpaid_leave_days,
                                        "absence_dates": absent_uncovered_dates},
                "statutory_rules": statutory_detail, "minimum_wage_rules": minimum_wage_detail}
        results.append(item)
        total_gross += gross
        total_net += net
        total_employer_cost += employer_cost
    return {"period_id": str(period.id), "period_name": period.name, "period_start": period.period_start,
            "period_end": period.period_end, "pay_date": period.pay_date, "status": "preview",
            "employee_count": len(results), "gross_total": money(total_gross), "net_total": money(total_net),
            "employer_cost_total": money(total_employer_cost), "warnings": sorted(set(warnings)), "items": results}
