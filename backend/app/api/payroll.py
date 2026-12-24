import csv
import io
import json
import uuid
from io import BytesIO
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from html import escape

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import HTMLResponse, StreamingResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from openpyxl import Workbook
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.api.deps import active_membership, current_user, require_permission
from app.database.session import get_db
from app.models import (AuditLog, Branch, Department, Employee, EmployeeTaxAdjustment, MinimumWageRule, OvertimeRecord,
                        PayComponent, PayrollApproval, PayrollCalendar, PayrollCompany, PayrollCorrection,
                        PayrollItem, PayrollLoan, PayrollLoanLedger, PayrollPeriod, PayrollRun, PayrollVariable,
                        Reimbursement, SalaryAssignment, SalaryAssignmentLine, PayStructure, PayStructureLine,
                        StatutoryRule, TaxConfiguration, TaxSlab, LeaveRequest)
from app.models.entities import Membership, Permission, RolePermission, User, UserRole
from app.schemas.payroll import (CalendarCreate, CompanyCreate, ComponentCreate, CorrectionCreate,
                                 DecisionInput, LoanAdjustmentCreate, LoanCreate, MinimumWageCreate, PayrollVariableCreate,
                                 PeriodCreate, ReimbursementCreate, RunPreviewRequest,
                                 ComplianceOverrideInput, PaymentMark, SalaryAssignmentCreate, StatutoryRuleCreate, StructureCreate,
                                 TaxAdjustmentCreate, TaxConfigCreate)
from app.services.payroll_engine import PayrollConfigurationError, build_payroll_preview

router = APIRouter(prefix="/payroll", tags=["payroll"])
VERIFICATION = {"verified", "awaiting_legal_verification", "superseded"}


def fail(status: int, code: str, message: str):
    raise HTTPException(status, detail={"code": code, "message": message})


def payroll_finalization_blockers(warnings: list[str]) -> list[str]:
    blocking_terms = ("awaiting legal verification", "no configured workday basis",
                      "no effective salary assignment")
    return [warning for warning in warnings if any(term in warning for term in blocking_terms)]


def json_safe(value):
    if isinstance(value, Decimal):
        return format(value, ".2f")
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    return value


async def audit(db: AsyncSession, organization_id, actor_id, action: str, resource: str, resource_id=None, details=None):
    db.add(AuditLog(organization_id=organization_id, actor_user_id=actor_id, action=action,
                    resource_type=resource, resource_id=str(resource_id) if resource_id else None,
                    details=json_safe(details or {})))


async def require_grant(db: AsyncSession, membership: Membership, key: str):
    from app.models import Permission, RolePermission, UserRole
    found = await db.scalar(select(UserRole.id).join(RolePermission, RolePermission.role_id == UserRole.role_id)
                            .join(Permission, Permission.id == RolePermission.permission_id)
                            .where(UserRole.membership_id == membership.id, Permission.key == key))
    if not found:
        fail(403, "permission_denied", "You do not have permission for this payroll operation")


def item_out(item: PayrollItem) -> dict:
    snap = item.snapshot or {}
    return {"id": str(item.id), "employee_id": str(item.employee_id), "employee_number": snap.get("employee_number"),
            "employee_name": snap.get("employee_name"), "province": snap.get("province"),
            "gross_earnings": item.gross_earnings, "taxable_income": item.taxable_income,
            "income_tax": item.income_tax, "employee_statutory": item.employee_statutory,
            "employer_statutory": item.employer_statutory, "other_deductions": item.other_deductions,
            "reimbursements": item.reimbursements, "net_pay": item.net_pay,
            "employer_cost": item.employer_cost, "snapshot": snap}


async def scoped_run(db: AsyncSession, organization_id, run_id, lock=False):
    query = select(PayrollRun).where(PayrollRun.id == run_id, PayrollRun.organization_id == organization_id)
    if lock:
        query = query.with_for_update()
    run = await db.scalar(query)
    if not run:
        fail(404, "payroll_run_not_found", "Payroll run was not found")
    return run


@router.get("/bootstrap")
async def payroll_bootstrap(membership=Depends(require_permission("payroll.read")), db: AsyncSession = Depends(get_db)):
    org = membership.organization_id
    return {
        "companies": [{"id": str(x.id), "code": x.code, "name": x.name, "legal_name": x.legal_name,
                       "currency": x.currency, "is_active": x.is_active} for x in (await db.scalars(select(PayrollCompany).where(PayrollCompany.organization_id == org).order_by(PayrollCompany.name))).all()],
        "calendars": [{"id": str(x.id), "code": x.code, "name": x.name, "period_type": x.period_type,
                       "proration_basis": x.proration_basis} for x in (await db.scalars(select(PayrollCalendar).where(PayrollCalendar.organization_id == org).order_by(PayrollCalendar.name))).all()],
        "components": [{"id": str(x.id), "code": x.code, "name": x.name, "component_type": x.component_type,
                        "calculation_type": x.calculation_type, "taxable": x.taxable, "included_in_gross": x.included_in_gross,
                        "statutory_wage": x.statutory_wage, "effective_from": x.effective_from,
                        "effective_until": x.effective_until, "is_active": x.is_active} for x in (await db.scalars(select(PayComponent).where(PayComponent.organization_id == org).order_by(PayComponent.code, PayComponent.effective_from.desc()))).all()],
        "structures": [{"id": str(x.id), "code": x.code, "name": x.name, "effective_from": x.effective_from,
                        "effective_until": x.effective_until} for x in (await db.scalars(select(PayStructure).where(PayStructure.organization_id == org).order_by(PayStructure.name))).all()],
        "periods": [{"id": str(x.id), "calendar_id": str(x.calendar_id), "name": x.name,
                     "period_start": x.period_start, "period_end": x.period_end, "pay_date": x.pay_date, "status": x.status}
                    for x in (await db.scalars(select(PayrollPeriod).where(PayrollPeriod.organization_id == org).order_by(PayrollPeriod.period_start.desc()))).all()],
    }


@router.get("/employee-options")
async def payroll_employee_options(membership=Depends(active_membership),
                                  db: AsyncSession = Depends(get_db)):
    permitted = await db.scalar(select(UserRole.id).join(RolePermission, RolePermission.role_id == UserRole.role_id)
        .join(Permission, Permission.id == RolePermission.permission_id)
        .where(UserRole.membership_id == membership.id,
               Permission.key.in_(["payroll.salary.manage", "payroll.loan.manage", "payroll.reimbursement.manage"])))
    if not permitted:
        fail(403, "permission_denied", "Salary, loan, or reimbursement management permission is required")
    employees = (await db.scalars(select(Employee).where(Employee.organization_id == membership.organization_id,
        Employee.archived_at.is_(None)).order_by(Employee.employee_number))).all()
    return [{"id": str(e.id), "employee_number": e.employee_number,
             "name": f"{e.first_name} {e.last_name}", "employment_type": e.employment_type,
             "employment_status": e.employment_status, "joining_date": e.joining_date} for e in employees]


@router.post("/companies", status_code=201)
async def create_company(payload: CompanyCreate, membership=Depends(require_permission("payroll.manage")),
                         user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    row = PayrollCompany(organization_id=membership.organization_id, **payload.model_dump())
    db.add(row)
    await audit(db, membership.organization_id, user.id, "payroll.company.created", "payroll_company", row.id)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback(); fail(409, "company_code_exists", "A payroll company with this code already exists")
    return {"id": str(row.id), "code": row.code, "name": row.name, "currency": row.currency}


@router.post("/calendars", status_code=201)
async def create_calendar(payload: CalendarCreate, membership=Depends(require_permission("payroll.manage")),
                          user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    if payload.period_type not in {"monthly", "custom"} or payload.proration_basis not in {"calendar_days", "working_days", "thirty_day"}:
        fail(422, "invalid_calendar", "Unsupported period type or proration basis")
    row = PayrollCalendar(organization_id=membership.organization_id, **payload.model_dump())
    db.add(row); await audit(db, membership.organization_id, user.id, "payroll.calendar.created", "payroll_calendar", row.id)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback(); fail(409, "calendar_code_exists", "A calendar with this code already exists")
    return {"id": str(row.id), "code": row.code, "name": row.name}


@router.post("/periods", status_code=201)
async def create_period(payload: PeriodCreate, membership=Depends(require_permission("payroll.manage")),
                        user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    org = membership.organization_id
    calendar_row = await db.scalar(select(PayrollCalendar).where(PayrollCalendar.id == payload.calendar_id,
                                                                  PayrollCalendar.organization_id == org))
    if not calendar_row:
        fail(404, "calendar_not_found", "Payroll calendar was not found")
    overlap = await db.scalar(select(PayrollPeriod.id).where(PayrollPeriod.organization_id == org,
        PayrollPeriod.calendar_id == payload.calendar_id, PayrollPeriod.period_start <= payload.period_end,
        PayrollPeriod.period_end >= payload.period_start))
    if overlap:
        fail(409, "period_overlap", "Payroll periods in a calendar cannot overlap")
    row = PayrollPeriod(organization_id=org, **payload.model_dump())
    db.add(row); await audit(db, org, user.id, "payroll.period.created", "payroll_period", row.id)
    await db.commit()
    return {"id": str(row.id), "name": row.name, "period_start": row.period_start, "period_end": row.period_end}


@router.post("/components", status_code=201)
async def create_component(payload: ComponentCreate, membership=Depends(require_permission("payroll.salary.manage")),
                           user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    if payload.component_type not in {"earning", "deduction", "employer_contribution"} or payload.calculation_type not in {"fixed", "percentage", "formula"}:
        fail(422, "invalid_component", "Unsupported component type or calculation type")
    if payload.effective_until and payload.effective_until < payload.effective_from:
        fail(422, "invalid_dates", "Component end date must not precede its start date")
    duplicate = await db.scalar(select(PayComponent.id).where(PayComponent.organization_id == membership.organization_id,
        PayComponent.code == payload.code, PayComponent.effective_from == payload.effective_from))
    if duplicate:
        fail(409, "component_revision_exists", "A component revision with this code and effective date exists")
    row = PayComponent(organization_id=membership.organization_id, **payload.model_dump())
    db.add(row); await audit(db, membership.organization_id, user.id, "payroll.component.created", "pay_component", row.id)
    await db.commit()
    return {"id": str(row.id), "code": row.code, "name": row.name}


@router.post("/structures", status_code=201)
async def create_structure(payload: StructureCreate, membership=Depends(require_permission("payroll.salary.manage")),
                           user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    org = membership.organization_id
    if payload.effective_until and payload.effective_until < payload.effective_from:
        fail(422, "invalid_dates", "Structure end date must not precede its start date")
    comp_ids = {line.component_id for line in payload.lines}
    comps = list((await db.scalars(select(PayComponent).where(PayComponent.organization_id == org,
                    PayComponent.id.in_(comp_ids)))).all()) if comp_ids else []
    if len(comps) != len(comp_ids):
        fail(422, "invalid_component", "All structure components must belong to this organization")
    row = PayStructure(organization_id=org, **payload.model_dump(exclude={"lines"}))
    db.add(row); await db.flush()
    for line in payload.lines:
        db.add(PayStructureLine(structure_id=row.id, **line.model_dump()))
    await audit(db, org, user.id, "payroll.structure.created", "pay_structure", row.id, {"component_count": len(payload.lines)})
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback(); fail(409, "structure_code_exists", "A structure revision with this code already exists")
    return {"id": str(row.id), "code": row.code, "name": row.name}


@router.post("/salary-assignments", status_code=201)
async def create_salary_assignment(payload: SalaryAssignmentCreate, membership=Depends(require_permission("payroll.salary.manage")),
                                   user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    org = membership.organization_id
    employee = await db.scalar(select(Employee).where(Employee.id == payload.employee_id,
                                                       Employee.organization_id == org).with_for_update())
    company = await db.scalar(select(PayrollCompany).where(PayrollCompany.id == payload.company_id,
                                                            PayrollCompany.organization_id == org, PayrollCompany.is_active.is_(True)))
    structure = await db.scalar(select(PayStructure).where(PayStructure.id == payload.structure_id, PayStructure.organization_id == org))
    if not employee or not company or not structure:
        fail(404, "payroll_scope_not_found", "Employee, company, or salary structure was not found in this organization")
    if payload.branch_id and not await db.scalar(select(Branch.id).where(Branch.id == payload.branch_id, Branch.organization_id == org)):
        fail(422, "invalid_branch", "Branch is outside the active organization")
    comp_ids = {line.component_id for line in payload.lines}
    comps = list((await db.scalars(select(PayComponent).where(PayComponent.organization_id == org,
                    PayComponent.id.in_(comp_ids)))).all()) if comp_ids else []
    if len(comps) != len(comp_ids):
        fail(422, "invalid_component", "All salary assignment components must belong to this organization")
    history = list((await db.scalars(select(SalaryAssignment).where(
        SalaryAssignment.organization_id == org, SalaryAssignment.employee_id == employee.id
    ).order_by(SalaryAssignment.effective_from).with_for_update())).all())
    prior = [row for row in history if row.effective_from <= payload.effective_from
             and (row.effective_until is None or row.effective_until >= payload.effective_from)]
    future = [row for row in history if row.effective_from > payload.effective_from]
    if len(prior) > 1:
        fail(409, "salary_history_overlap", "Existing salary history has overlapping assignments")
    next_assignment = min(future, key=lambda row: row.effective_from) if future else None
    if prior:
        old = prior[0]
        if old.effective_from == payload.effective_from:
            fail(409, "salary_revision_exists", "A salary assignment already starts on this date")
        old.effective_until = payload.effective_from - timedelta(days=1)
    new_effective_until = next_assignment.effective_from - timedelta(days=1) if next_assignment else None
    row = SalaryAssignment(organization_id=org, employee_id=employee.id, company_id=company.id,
        branch_id=payload.branch_id, structure_id=structure.id, province=payload.province,
        basic_salary=payload.basic_salary, effective_from=payload.effective_from,
        effective_until=new_effective_until, reason=payload.reason, created_by=user.id)
    db.add(row); await db.flush()
    for line in payload.lines:
        db.add(SalaryAssignmentLine(assignment_id=row.id, **line.model_dump()))
    await audit(db, org, user.id, "payroll.salary_assignment.created", "salary_assignment", row.id,
                {"employee_id": employee.id, "basic_salary": payload.basic_salary, "effective_from": payload.effective_from,
                 "reason": payload.reason, "replaced_assignment_id": prior[0].id if prior else None,
                 "next_assignment_id": next_assignment.id if next_assignment else None})
    await db.commit()
    return {"id": str(row.id), "employee_id": str(employee.id), "effective_from": row.effective_from,
            "effective_until": row.effective_until, "basic_salary": row.basic_salary}


@router.get("/salary-assignments/{employee_id}")
async def salary_history(employee_id: uuid.UUID, membership=Depends(require_permission("payroll.salary.manage")),
                         db: AsyncSession = Depends(get_db)):
    employee = await db.scalar(select(Employee).where(Employee.id == employee_id,
                                                       Employee.organization_id == membership.organization_id))
    if not employee:
        fail(404, "employee_not_found", "Employee was not found")
    rows = (await db.scalars(select(SalaryAssignment).where(SalaryAssignment.organization_id == membership.organization_id,
                    SalaryAssignment.employee_id == employee_id).order_by(SalaryAssignment.effective_from.desc()))).all()
    return [{"id": str(x.id), "company_id": str(x.company_id), "branch_id": str(x.branch_id) if x.branch_id else None,
             "structure_id": str(x.structure_id), "province": x.province, "basic_salary": x.basic_salary,
             "effective_from": x.effective_from, "effective_until": x.effective_until, "reason": x.reason} for x in rows]


@router.post("/tax-configurations", status_code=201)
async def create_tax_config(payload: TaxConfigCreate, membership=Depends(require_permission("payroll.tax.manage")),
                            user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    org = membership.organization_id
    if payload.effective_until < payload.effective_from or payload.verification_status not in VERIFICATION:
        fail(422, "invalid_tax_configuration", "Tax dates or verification status are invalid")
    if await db.scalar(select(TaxConfiguration.id).where(TaxConfiguration.organization_id == org,
                                                         TaxConfiguration.tax_year == payload.tax_year)):
        fail(409, "tax_year_exists", "A tax configuration already exists for this tax year")
    row = TaxConfiguration(organization_id=org, tax_year=payload.tax_year, effective_from=payload.effective_from,
        effective_until=payload.effective_until, surcharge_threshold=payload.surcharge_threshold,
        surcharge_rate=payload.surcharge_rate, source_url=payload.source_url, source_reference=payload.source_reference,
        verification_status=payload.verification_status, configured_by=user.id)
    db.add(row); await db.flush()
    for position, slab in enumerate(payload.slabs):
        db.add(TaxSlab(configuration_id=row.id, position=position, **slab.model_dump()))
    await audit(db, org, user.id, "payroll.tax_configuration.created", "payroll_tax_configuration", row.id,
                {"tax_year": payload.tax_year, "source_url": payload.source_url, "verification_status": payload.verification_status})
    await db.commit()
    return {"id": str(row.id), "tax_year": row.tax_year, "verification_status": row.verification_status}


@router.get("/tax-configurations")
async def list_tax_configs(membership=Depends(require_permission("payroll.read")), db: AsyncSession = Depends(get_db)):
    result = []
    for row in (await db.scalars(select(TaxConfiguration).where(TaxConfiguration.organization_id == membership.organization_id).order_by(TaxConfiguration.tax_year.desc()))).all():
        slabs = (await db.scalars(select(TaxSlab).where(TaxSlab.configuration_id == row.id).order_by(TaxSlab.position))).all()
        result.append({"id": str(row.id), "tax_year": row.tax_year, "effective_from": row.effective_from,
            "effective_until": row.effective_until, "source_url": row.source_url, "source_reference": row.source_reference,
            "verification_status": row.verification_status, "surcharge_threshold": row.surcharge_threshold,
            "surcharge_rate": row.surcharge_rate, "slabs": [{"lower_bound": s.lower_bound, "upper_bound": s.upper_bound,
            "base_tax": s.base_tax, "marginal_rate": s.marginal_rate} for s in slabs]})
    return result


@router.post("/statutory-rules", status_code=201)
async def create_statutory_rule(payload: StatutoryRuleCreate, membership=Depends(require_permission("payroll.statutory.manage")),
                                user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    if payload.verification_status not in VERIFICATION or (payload.effective_until and payload.effective_until < payload.effective_from):
        fail(422, "invalid_statutory_rule", "Statutory rule dates or verification status are invalid")
    overlaps = await db.scalar(select(StatutoryRule.id).where(
        StatutoryRule.organization_id == membership.organization_id,
        StatutoryRule.scheme == payload.scheme,
        StatutoryRule.jurisdiction == payload.jurisdiction,
        StatutoryRule.province == payload.province,
        StatutoryRule.employee_class == payload.employee_class,
        StatutoryRule.effective_from <= (payload.effective_until or date.max),
        (StatutoryRule.effective_until.is_(None) | (StatutoryRule.effective_until >= payload.effective_from)),
    ).limit(1))
    if overlaps:
        fail(409, "statutory_rule_overlap", "An overlapping rule exists for this scheme, jurisdiction and employee class")
    row = StatutoryRule(organization_id=membership.organization_id, **payload.model_dump())
    db.add(row); await audit(db, membership.organization_id, user.id, "payroll.statutory_rule.created", "statutory_rule", row.id,
                             {"scheme": row.scheme, "province": row.province, "verification_status": row.verification_status,
                              "source_url": row.source_url})
    await db.commit()
    return {"id": str(row.id), "scheme": row.scheme, "province": row.province, "verification_status": row.verification_status}


@router.get("/statutory-rules")
async def list_statutory_rules(membership=Depends(require_permission("payroll.read")), db: AsyncSession = Depends(get_db)):
    rows = (await db.scalars(select(StatutoryRule).where(StatutoryRule.organization_id == membership.organization_id)
                             .order_by(StatutoryRule.scheme, StatutoryRule.province, StatutoryRule.effective_from.desc()))).all()
    return [{"id": str(x.id), "scheme": x.scheme, "jurisdiction": x.jurisdiction,
             "calculation_basis": x.calculation_basis, "province": x.province, "employee_class": x.employee_class,
             "employer_rate": x.employer_rate, "employee_rate": x.employee_rate, "wage_floor": x.wage_floor,
             "wage_ceiling": x.wage_ceiling, "eligibility": x.eligibility, "effective_from": x.effective_from,
             "effective_until": x.effective_until, "source_url": x.source_url, "source_reference": x.source_reference,
             "verification_status": x.verification_status} for x in rows]


@router.post("/minimum-wage-rules", status_code=201)
async def create_minimum_wage(payload: MinimumWageCreate, membership=Depends(require_permission("payroll.statutory.manage")),
                              user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    if payload.wage_basis not in {"monthly", "daily"} or payload.verification_status not in VERIFICATION:
        fail(422, "invalid_minimum_wage", "Wage basis or verification status is invalid")
    if payload.effective_until and payload.effective_until < payload.effective_from:
        fail(422, "invalid_minimum_wage", "Effective end date precedes start date")
    overlaps = await db.scalar(select(MinimumWageRule.id).where(
        MinimumWageRule.organization_id == membership.organization_id,
        MinimumWageRule.province == payload.province,
        MinimumWageRule.employee_class == payload.employee_class,
        MinimumWageRule.effective_from <= (payload.effective_until or date.max),
        (MinimumWageRule.effective_until.is_(None) | (MinimumWageRule.effective_until >= payload.effective_from)),
    ).limit(1))
    if overlaps:
        fail(409, "minimum_wage_rule_overlap", "An overlapping rule exists for this province and employee class")
    row = MinimumWageRule(organization_id=membership.organization_id, **payload.model_dump())
    db.add(row); await audit(db, membership.organization_id, user.id, "payroll.minimum_wage.created", "minimum_wage_rule", row.id,
                             {"province": row.province, "amount": row.amount, "effective_from": row.effective_from,
                              "source_url": row.source_url})
    await db.commit()
    return {"id": str(row.id), "province": row.province, "amount": row.amount, "verification_status": row.verification_status}


@router.get("/minimum-wage-rules")
async def list_minimum_wage_rules(membership=Depends(require_permission("payroll.statutory.manage")),
                                  db: AsyncSession = Depends(get_db)):
    rows = (await db.scalars(select(MinimumWageRule).where(
        MinimumWageRule.organization_id == membership.organization_id
    ).order_by(MinimumWageRule.province, MinimumWageRule.effective_from.desc()))).all()
    return [{"id": str(x.id), "province": x.province, "employee_class": x.employee_class,
             "wage_basis": x.wage_basis, "amount": x.amount, "assumed_workdays": x.assumed_workdays,
             "effective_from": x.effective_from, "effective_until": x.effective_until,
             "source_url": x.source_url, "source_reference": x.source_reference,
             "verification_status": x.verification_status} for x in rows]


@router.post("/tax-adjustments", status_code=201)
async def create_tax_adjustment(payload: TaxAdjustmentCreate, membership=Depends(require_permission("payroll.tax.manage")),
                                user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    if payload.adjustment_type not in {"prior_tax_paid", "tax_credit", "extra_withholding", "prior_taxable_income"}:
        fail(422, "invalid_tax_adjustment", "Unsupported tax adjustment type")
    if not await db.scalar(select(Employee.id).where(Employee.id == payload.employee_id,
                                                      Employee.organization_id == membership.organization_id)):
        fail(404, "employee_not_found", "Employee was not found")
    row = EmployeeTaxAdjustment(organization_id=membership.organization_id, approved_by=user.id, **payload.model_dump())
    db.add(row); await audit(db, membership.organization_id, user.id, "payroll.tax_adjustment.created", "tax_adjustment", row.id,
                             {"employee_id": row.employee_id, "amount": row.amount, "reason": row.reason})
    await db.commit()
    return {"id": str(row.id), "tax_year": row.tax_year, "amount": row.amount}


@router.post("/loans", status_code=201)
async def create_loan(payload: LoanCreate, membership=Depends(require_permission("payroll.loan.manage")),
                      user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    if not await db.scalar(select(Employee.id).where(Employee.id == payload.employee_id,
                                                      Employee.organization_id == membership.organization_id)):
        fail(404, "employee_not_found", "Employee was not found")
    row = PayrollLoan(organization_id=membership.organization_id, approved_by=user.id,
        remaining_balance=payload.principal, **payload.model_dump())
    db.add(row); await audit(db, membership.organization_id, user.id, "payroll.loan.created", "payroll_loan", row.id,
                             {"employee_id": row.employee_id, "principal": row.principal, "reason": row.reason})
    await db.commit()
    return {"id": str(row.id), "remaining_balance": row.remaining_balance, "status": row.status}


@router.get("/loans")
async def list_loans(membership=Depends(require_permission("payroll.loan.manage")), db: AsyncSession = Depends(get_db)):
    rows = (await db.scalars(select(PayrollLoan).where(PayrollLoan.organization_id == membership.organization_id)
                             .order_by(PayrollLoan.created_at.desc()))).all()
    return [{"id": str(x.id), "employee_id": str(x.employee_id), "loan_type": x.loan_type,
             "principal": x.principal, "installment_amount": x.installment_amount,
             "remaining_balance": x.remaining_balance, "starts_on": x.starts_on, "status": x.status,
             "reason": x.reason} for x in rows]


@router.post("/loans/{loan_id}/adjustments", status_code=201)
async def adjust_loan(loan_id: uuid.UUID, payload: LoanAdjustmentCreate,
                      membership=Depends(require_permission("payroll.loan.manage")),
                      user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    loan = await db.scalar(select(PayrollLoan).where(
        PayrollLoan.id == loan_id, PayrollLoan.organization_id == membership.organization_id
    ).with_for_update())
    if not loan:
        fail(404, "loan_not_found", "Loan or advance was not found")
    existing = await db.scalar(select(PayrollLoanLedger).where(
        PayrollLoanLedger.idempotency_key == payload.idempotency_key))
    if existing:
        expected_type = "repayment" if payload.action == "manual_repayment" else payload.action
        if existing.loan_id == loan.id and existing.amount == payload.amount and existing.entry_type == expected_type:
            return {"id": str(existing.id), "remaining_balance": loan.remaining_balance, "idempotent_replay": True}
        fail(409, "idempotency_key_reused", "This idempotency key was already used for another loan transaction")
    if payload.action == "manual_repayment":
        if payload.amount > loan.remaining_balance:
            fail(422, "repayment_exceeds_balance", "Manual repayment exceeds the outstanding loan balance")
        loan.remaining_balance -= payload.amount
        ledger_type = "repayment"
    elif payload.action == "adjustment_decrease":
        if payload.amount > loan.remaining_balance:
            fail(422, "adjustment_exceeds_balance", "Balance reduction exceeds the outstanding loan balance")
        loan.remaining_balance -= payload.amount
        ledger_type = "adjustment_decrease"
    else:
        loan.remaining_balance += payload.amount
        ledger_type = "adjustment_increase"
    loan.status = "repaid" if loan.remaining_balance == 0 else "active"
    row = PayrollLoanLedger(organization_id=membership.organization_id, loan_id=loan.id,
        amount=payload.amount, entry_type=ledger_type, idempotency_key=payload.idempotency_key,
        reason=payload.reason, created_by=user.id)
    db.add(row)
    await audit(db, membership.organization_id, user.id, "payroll.loan.adjusted", "payroll_loan", loan.id,
                {"entry_type": ledger_type, "amount": payload.amount, "reason": payload.reason,
                 "idempotency_key": payload.idempotency_key})
    await db.commit()
    return {"id": str(row.id), "remaining_balance": loan.remaining_balance, "status": loan.status}


@router.get("/loans/{loan_id}/ledger")
async def loan_ledger(loan_id: uuid.UUID, membership=Depends(require_permission("payroll.loan.manage")),
                      db: AsyncSession = Depends(get_db)):
    if not await db.scalar(select(PayrollLoan.id).where(
        PayrollLoan.id == loan_id, PayrollLoan.organization_id == membership.organization_id)):
        fail(404, "loan_not_found", "Loan or advance was not found")
    entries = (await db.scalars(select(PayrollLoanLedger).where(
        PayrollLoanLedger.loan_id == loan_id,
        PayrollLoanLedger.organization_id == membership.organization_id
    ).order_by(PayrollLoanLedger.created_at, PayrollLoanLedger.id))).all()
    return [{"id": str(x.id), "amount": x.amount, "entry_type": x.entry_type,
             "payroll_run_id": str(x.payroll_run_id) if x.payroll_run_id else None,
             "reason": x.reason, "created_at": x.created_at} for x in entries]


@router.get("/my-payroll-profile")
async def my_payroll_profile(membership=Depends(require_permission("payroll.reimbursement.submit")),
                             user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    employee = await db.scalar(select(Employee).where(
        Employee.organization_id == membership.organization_id, Employee.user_id == user.id))
    if not employee:
        fail(404, "employee_not_found", "No employee profile is linked to this account")
    return {"employee_id": str(employee.id), "employee_number": employee.employee_number,
            "name": f"{employee.first_name} {employee.last_name}"}


@router.post("/reimbursements", status_code=201)
async def submit_reimbursement(payload: ReimbursementCreate, membership=Depends(active_membership),
                               user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    employee = await db.scalar(select(Employee).where(Employee.id == payload.employee_id,
                                                       Employee.organization_id == membership.organization_id))
    if not employee:
        fail(404, "employee_not_found", "Employee was not found")
    try:
        await require_grant(db, membership, "payroll.reimbursement.manage")
    except HTTPException:
        await require_grant(db, membership, "payroll.reimbursement.submit")
        if employee.user_id != user.id:
            fail(403, "employee_self_service_only", "Employees may submit reimbursements only for their own linked profile")
    row = Reimbursement(organization_id=membership.organization_id, **payload.model_dump())
    db.add(row); await audit(db, membership.organization_id, user.id, "payroll.reimbursement.submitted", "reimbursement", row.id,
                             {"employee_id": row.employee_id, "amount": row.amount})
    await db.commit()
    return {"id": str(row.id), "status": row.status}


@router.get("/reimbursements")
async def list_reimbursements(membership=Depends(require_permission("payroll.reimbursement.manage")),
                              db: AsyncSession = Depends(get_db)):
    rows = (await db.scalars(select(Reimbursement).where(
        Reimbursement.organization_id == membership.organization_id
    ).order_by(Reimbursement.incurred_on.desc(), Reimbursement.created_at.desc()))).all()
    return [{"id": str(row.id), "employee_id": str(row.employee_id), "amount": row.amount,
             "description": row.description, "incurred_on": row.incurred_on, "status": row.status,
             "paid_run_id": str(row.paid_run_id) if row.paid_run_id else None} for row in rows]


@router.post("/variables", status_code=201)
async def create_variable(payload: PayrollVariableCreate, membership=Depends(require_permission("payroll.manage")),
                          user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    org = membership.organization_id
    period = await db.scalar(select(PayrollPeriod).where(PayrollPeriod.id == payload.period_id, PayrollPeriod.organization_id == org))
    employee = await db.scalar(select(Employee).where(Employee.id == payload.employee_id, Employee.organization_id == org))
    component = await db.scalar(select(PayComponent).where(PayComponent.id == payload.component_id, PayComponent.organization_id == org))
    if not period or not employee or not component or component.component_type == "employer_contribution":
        fail(404, "payroll_scope_not_found", "Period, employee, or valid earning/deduction component was not found")
    if await db.scalar(select(PayrollRun.id).where(PayrollRun.organization_id == org, PayrollRun.period_id == period.id)):
        fail(409, "payroll_already_started", "Variable pay cannot change after the payroll run has been created")
    row = PayrollVariable(organization_id=org, status="pending", **payload.model_dump())
    db.add(row); await audit(db, org, user.id, "payroll.variable.submitted", "payroll_variable", row.id,
                             {"employee_id": employee.id, "amount": row.amount, "reason": row.reason})
    await db.commit()
    return {"id": str(row.id), "status": row.status}


@router.post("/variables/{variable_id}/approve")
async def approve_variable(variable_id: uuid.UUID, payload: DecisionInput,
                           membership=Depends(require_permission("payroll.approve")), user: User = Depends(current_user),
                           db: AsyncSession = Depends(get_db)):
    row = await db.scalar(select(PayrollVariable).where(PayrollVariable.id == variable_id,
        PayrollVariable.organization_id == membership.organization_id).with_for_update())
    if not row or row.run_id:
        fail(404, "variable_not_found", "Pending variable pay record was not found")
    if row.status != "pending":
        fail(409, "variable_already_decided", "Variable pay record is no longer pending")
    row.status = "approved"; row.approved_by = user.id
    await audit(db, membership.organization_id, user.id, "payroll.variable.approved", "payroll_variable", row.id,
                {"reason": payload.reason})
    await db.commit()
    return {"id": str(row.id), "status": row.status}


@router.post("/reimbursements/{reimbursement_id}/approve")
async def approve_reimbursement(reimbursement_id: uuid.UUID, payload: DecisionInput,
                                membership=Depends(require_permission("payroll.reimbursement.manage")),
                                user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    row = await db.scalar(select(Reimbursement).where(Reimbursement.id == reimbursement_id,
        Reimbursement.organization_id == membership.organization_id).with_for_update())
    if not row or row.paid_run_id:
        fail(404, "reimbursement_not_found", "Pending reimbursement was not found")
    if row.status != "pending":
        fail(409, "reimbursement_already_decided", "Reimbursement is no longer pending")
    row.status = "approved"; row.approved_by = user.id
    await audit(db, membership.organization_id, user.id, "payroll.reimbursement.approved", "reimbursement", row.id,
                {"reason": payload.reason})
    await db.commit()
    return {"id": str(row.id), "status": row.status}


@router.post("/reimbursements/{reimbursement_id}/reject")
async def reject_reimbursement(reimbursement_id: uuid.UUID, payload: DecisionInput,
                               membership=Depends(require_permission("payroll.reimbursement.manage")),
                               user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    row = await db.scalar(select(Reimbursement).where(
        Reimbursement.id == reimbursement_id, Reimbursement.organization_id == membership.organization_id
    ).with_for_update())
    if not row or row.paid_run_id:
        fail(404, "reimbursement_not_found", "Pending reimbursement was not found")
    if row.status != "pending":
        fail(409, "reimbursement_already_decided", "Reimbursement is no longer pending")
    row.status = "rejected"
    row.approved_by = user.id
    await audit(db, membership.organization_id, user.id, "payroll.reimbursement.rejected", "reimbursement", row.id,
                {"reason": payload.reason})
    await db.commit()
    return {"id": str(row.id), "status": row.status}


@router.post("/preview")
async def preview_payroll(payload: RunPreviewRequest, membership=Depends(require_permission("payroll.manage")),
                          db: AsyncSession = Depends(get_db)):
    try:
        return json_safe(await build_payroll_preview(db, membership.organization_id, payload))
    except PayrollConfigurationError as exc:
        await db.rollback(); fail(422, "payroll_configuration_error", str(exc))


@router.post("/runs", status_code=201)
async def create_run(payload: RunPreviewRequest, membership=Depends(require_permission("payroll.manage")),
                     user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    org = membership.organization_id
    period = await db.scalar(select(PayrollPeriod).where(PayrollPeriod.id == payload.period_id,
                                                          PayrollPeriod.organization_id == org).with_for_update())
    if not period:
        fail(404, "period_not_found", "Payroll period was not found")
    existing_runs = list((await db.scalars(select(PayrollRun).where(
        PayrollRun.organization_id == org, PayrollRun.period_id == period.id).with_for_update())).all())
    if any(run.status != "cancelled" for run in existing_runs):
        fail(409, "payroll_run_exists", "An active payroll run already exists for this period")
    try:
        preview = await build_payroll_preview(db, org, payload)
    except PayrollConfigurationError as exc:
        await db.rollback(); fail(422, "payroll_configuration_error", str(exc))
    run = PayrollRun(organization_id=org, period_id=period.id,
                     revision=max((x.revision for x in existing_runs), default=0) + 1,
                     status="calculated", created_by=user.id,
                     warnings=preview["warnings"])
    db.add(run); await db.flush()
    for item in preview["items"]:
        snap = json_safe(item)
        db.add(PayrollItem(organization_id=org, run_id=run.id, employee_id=uuid.UUID(item["employee_id"]),
            salary_assignment_id=uuid.UUID(item["salary_assignment_id"]), gross_earnings=item["gross_earnings"],
            taxable_income=item["taxable_income"], income_tax=item["income_tax"],
            employee_statutory=item["employee_statutory"], employer_statutory=item["employer_statutory"],
            other_deductions=item["other_deductions"], reimbursements=item["reimbursements"],
            net_pay=item["net_pay"], employer_cost=item["employer_cost"], snapshot=snap))
        for value_id in item["variable_ids"]:
            variable = await db.get(PayrollVariable, uuid.UUID(value_id));
            if variable and variable.organization_id == org and not variable.run_id:
                variable.run_id = run.id
        for reimbursement_id in item["reimbursement_ids"]:
            reimbursement = await db.get(Reimbursement, uuid.UUID(reimbursement_id))
            if reimbursement and reimbursement.organization_id == org and not reimbursement.paid_run_id:
                reimbursement.paid_run_id = run.id
    await audit(db, org, user.id, "payroll.run.calculated", "payroll_run", run.id,
                {"period_id": period.id, "employees": preview["employee_count"], "gross_total": preview["gross_total"],
                 "net_total": preview["net_total"], "warnings": preview["warnings"]})
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback(); fail(409, "payroll_run_exists", "Another request already created payroll for this period")
    return {"id": str(run.id), "status": run.status, **json_safe(preview)}


@router.get("/runs")
async def list_runs(membership=Depends(require_permission("payroll.read")), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(PayrollRun, PayrollPeriod).join(PayrollPeriod, PayrollPeriod.id == PayrollRun.period_id)
        .where(PayrollRun.organization_id == membership.organization_id).order_by(PayrollPeriod.period_start.desc()))).all()
    result = []
    for run, period in rows:
        items = (await db.scalars(select(PayrollItem).where(PayrollItem.run_id == run.id))).all()
        result.append({"id": str(run.id), "period_id": str(period.id), "period_name": period.name,
            "period_start": period.period_start, "period_end": period.period_end, "pay_date": period.pay_date,
            "status": run.status, "employee_count": len(items), "gross_total": sum((x.gross_earnings for x in items), Decimal("0")),
            "net_total": sum((x.net_pay for x in items), Decimal("0")), "warnings": run.warnings,
            "created_at": run.created_at, "finalized_at": run.finalized_at})
    return result


@router.get("/runs/{run_id}")
async def get_run(run_id: uuid.UUID, membership=Depends(require_permission("payroll.read")), db: AsyncSession = Depends(get_db)):
    run = await scoped_run(db, membership.organization_id, run_id)
    period = await db.get(PayrollPeriod, run.period_id)
    items = (await db.scalars(select(PayrollItem).where(PayrollItem.organization_id == membership.organization_id,
                                                       PayrollItem.run_id == run.id).order_by(PayrollItem.id))).all()
    return {"id": str(run.id), "period_id": str(period.id), "period_name": period.name,
            "period_start": period.period_start, "period_end": period.period_end, "pay_date": period.pay_date,
            "status": run.status, "warnings": run.warnings, "accounting_status": run.accounting_status,
            "items": [item_out(item) for item in items]}


@router.post("/runs/{run_id}/submit")
async def submit_run(run_id: uuid.UUID, membership=Depends(require_permission("payroll.manage")),
                     user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    run = await scoped_run(db, membership.organization_id, run_id, lock=True)
    if run.status != "calculated":
        fail(409, "invalid_payroll_transition", "Only a calculated payroll run can be submitted")
    run.status = "pending_approval"
    db.add(PayrollApproval(organization_id=membership.organization_id, run_id=run.id,
                           approver_user_id=user.id, action="submitted"))
    await audit(db, membership.organization_id, user.id, "payroll.run.submitted", "payroll_run", run.id)
    await db.commit()
    return {"id": str(run.id), "status": run.status}


@router.post("/runs/{run_id}/approve")
async def approve_run(run_id: uuid.UUID, payload: DecisionInput,
                      membership=Depends(require_permission("payroll.approve")), user: User = Depends(current_user),
                      db: AsyncSession = Depends(get_db)):
    run = await scoped_run(db, membership.organization_id, run_id, lock=True)
    if run.status != "pending_approval":
        fail(409, "invalid_payroll_transition", "Only pending payroll runs can be approved")
    if run.created_by == user.id:
        fail(403, "four_eyes_required", "The payroll creator cannot approve the same payroll run")
    run.status = "approved"; run.approved_by = user.id; run.approved_at = datetime.now(timezone.utc)
    db.add(PayrollApproval(organization_id=membership.organization_id, run_id=run.id,
                           approver_user_id=user.id, action="approved", reason=payload.reason))
    await audit(db, membership.organization_id, user.id, "payroll.run.approved", "payroll_run", run.id,
                {"reason": payload.reason})
    await db.commit()
    return {"id": str(run.id), "status": run.status}


@router.post("/runs/{run_id}/compliance-override")
async def override_payroll_compliance(run_id: uuid.UUID, payload: ComplianceOverrideInput,
                                      membership=Depends(require_permission("payroll.finalize")),
                                      user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    run = await scoped_run(db, membership.organization_id, run_id, lock=True)
    if run.status not in {"calculated", "pending_approval", "approved"}:
        fail(409, "invalid_payroll_transition", "Compliance overrides must be recorded before finalization")
    override_warnings = [warning for warning in (run.warnings or []) if "below configured " in warning]
    if not override_warnings:
        fail(409, "no_override_required", "This payroll run has no minimum-wage validation warning to override")
    override = {"actor_user_id": str(user.id), "reason": payload.reason.strip(),
                "warnings": override_warnings,
                "recorded_at": datetime.now(timezone.utc).isoformat()}
    run.compliance_overrides = [*(run.compliance_overrides or []), override]
    await audit(db, membership.organization_id, user.id, "payroll.compliance.override", "payroll_run", run.id,
                {"reason": payload.reason.strip(), "warnings": run.warnings})
    await db.commit()
    return {"id": str(run.id), "compliance_overrides": run.compliance_overrides}


@router.post("/runs/{run_id}/finalize")
async def finalize_run(run_id: uuid.UUID, payload: DecisionInput,
                       membership=Depends(require_permission("payroll.finalize")), user: User = Depends(current_user),
                       db: AsyncSession = Depends(get_db)):
    run = await scoped_run(db, membership.organization_id, run_id, lock=True)
    if run.status != "approved":
        fail(409, "invalid_payroll_transition", "Only approved payroll runs can be finalized")
    if not payload.reason or len(payload.reason.strip()) < 5:
        fail(422, "reason_required", "A finalization reason is required")
    if run.approved_by == user.id or run.created_by == user.id:
        fail(403, "four_eyes_required", "Payroll creation, approval, and finalization require separate users")
    hard_blocks = payroll_finalization_blockers(run.warnings or [])
    if hard_blocks:
        fail(409, "unverified_compliance_configuration",
             "Payroll cannot be finalized while tax or statutory configurations are unverified or incomplete")
    wage_warnings = [warning for warning in (run.warnings or []) if "below configured " in warning]
    overridden_warnings = {warning for entry in (run.compliance_overrides or [])
                           for warning in entry.get("warnings", [])}
    if wage_warnings and not set(wage_warnings).issubset(overridden_warnings):
        fail(409, "minimum_wage_validation_failed",
             "Record an authorized minimum-wage override with a reason before finalizing")
    items = (await db.scalars(select(PayrollItem).where(PayrollItem.organization_id == membership.organization_id,
                                                       PayrollItem.run_id == run.id).with_for_update())).all()
    for item in items:
        for loan_line in item.snapshot.get("loan_lines", []):
            loan_id = uuid.UUID(loan_line["loan_id"])
            loan = await db.scalar(select(PayrollLoan).where(PayrollLoan.id == loan_id,
                PayrollLoan.organization_id == membership.organization_id, PayrollLoan.employee_id == item.employee_id).with_for_update())
            amount = Decimal(loan_line["amount"])
            key = f"payroll:{run.id}:loan:{loan_id}"
            if loan and not await db.scalar(select(PayrollLoanLedger.id).where(PayrollLoanLedger.idempotency_key == key)):
                if amount > loan.remaining_balance:
                    fail(409, "loan_balance_changed", "Loan balance changed after payroll calculation; cancel and recalculate")
                loan.remaining_balance -= amount
                if loan.remaining_balance == 0:
                    loan.status = "repaid"
                db.add(PayrollLoanLedger(organization_id=membership.organization_id, loan_id=loan.id,
                    payroll_run_id=run.id, amount=amount, entry_type="repayment", idempotency_key=key,
                    reason=f"Payroll run {run.id} deduction", created_by=user.id))
    run.status = "finalized"; run.finalized_by = user.id; run.finalized_at = datetime.now(timezone.utc)
    db.add(PayrollApproval(organization_id=membership.organization_id, run_id=run.id,
                           approver_user_id=user.id, action="finalized", reason=payload.reason))
    await audit(db, membership.organization_id, user.id, "payroll.run.finalized", "payroll_run", run.id,
                {"reason": payload.reason, "employee_count": len(items)})
    await db.commit()
    return {"id": str(run.id), "status": run.status, "finalized_at": run.finalized_at}


@router.post("/runs/{run_id}/mark-paid")
async def mark_paid(run_id: uuid.UUID, payload: PaymentMark,
                    membership=Depends(require_permission("payroll.finalize")), user: User = Depends(current_user),
                    db: AsyncSession = Depends(get_db)):
    run = await scoped_run(db, membership.organization_id, run_id, lock=True)
    if run.status == "paid":
        if run.payment_reference == payload.payment_reference:
            return {"id": str(run.id), "status": run.status, "payment_reference": run.payment_reference}
        fail(409, "already_paid", "This payroll run was already marked paid using another reference")
    if run.status != "finalized":
        fail(409, "run_not_finalized", "Only finalized payroll can be marked paid")
    if await db.scalar(select(PayrollRun.id).where(PayrollRun.organization_id == membership.organization_id,
        PayrollRun.payment_reference == payload.payment_reference, PayrollRun.id != run.id)):
        fail(409, "payment_reference_used", "Payment reference is already recorded for another payroll run")
    run.status = "paid"; run.payment_reference = payload.payment_reference
    run.payment_processed_at = datetime.now(timezone.utc)
    await audit(db, membership.organization_id, user.id, "payroll.run.marked_paid", "payroll_run", run.id,
                {"payment_reference": payload.payment_reference, "reason": payload.reason})
    await db.commit()
    return {"id": str(run.id), "status": run.status, "payment_reference": run.payment_reference}


@router.post("/runs/{run_id}/cancel")
async def cancel_run(run_id: uuid.UUID, payload: DecisionInput,
                     membership=Depends(require_permission("payroll.manage")), user: User = Depends(current_user),
                     db: AsyncSession = Depends(get_db)):
    if not payload.reason or len(payload.reason.strip()) < 5:
        fail(422, "reason_required", "A cancellation reason is required")
    run = await scoped_run(db, membership.organization_id, run_id, lock=True)
    if run.status in {"finalized", "paid", "cancelled"}:
        fail(409, "invalid_payroll_transition", "Finalized or cancelled payroll cannot be cancelled")
    run.status = "cancelled"
    for variable in (await db.scalars(select(PayrollVariable).where(PayrollVariable.run_id == run.id))).all():
        variable.run_id = None
    for reimbursement in (await db.scalars(select(Reimbursement).where(Reimbursement.paid_run_id == run.id))).all():
        reimbursement.paid_run_id = None
    await audit(db, membership.organization_id, user.id, "payroll.run.cancelled", "payroll_run", run.id,
                {"reason": payload.reason})
    await db.commit()
    return {"id": str(run.id), "status": run.status}


@router.post("/runs/{run_id}/corrections", status_code=201)
async def create_correction(run_id: uuid.UUID, payload: CorrectionCreate,
                            membership=Depends(require_permission("payroll.correct")), user: User = Depends(current_user),
                            db: AsyncSession = Depends(get_db)):
    run = await scoped_run(db, membership.organization_id, run_id)
    if run.status not in {"finalized", "paid"}:
        fail(409, "run_not_finalized", "Corrections are only attached to a finalized payroll run")
    if payload.correction_type not in {"adjustment", "reversal"}:
        fail(422, "invalid_correction_type", "Correction type must be adjustment or reversal")
    if payload.employee_id and not await db.scalar(select(PayrollItem.id).where(
        PayrollItem.organization_id == membership.organization_id, PayrollItem.run_id == run.id,
        PayrollItem.employee_id == payload.employee_id)):
        fail(404, "payroll_item_not_found", "Employee is not included in this payroll run")
    row = PayrollCorrection(organization_id=membership.organization_id, original_run_id=run.id,
        actor_user_id=user.id, **payload.model_dump())
    db.add(row); await audit(db, membership.organization_id, user.id, "payroll.correction.created", "payroll_correction", row.id,
                             {"run_id": run.id, "employee_id": row.employee_id, "amount": row.amount,
                              "correction_type": row.correction_type, "reason": row.reason})
    await db.commit()
    return {"id": str(row.id), "correction_type": row.correction_type, "amount": row.amount}


@router.get("/employees/{employee_id}/payslips")
async def employee_payslips(employee_id: uuid.UUID, membership=Depends(require_permission("payroll.read")),
                            db: AsyncSession = Depends(get_db)):
    employee = await db.scalar(select(Employee).where(Employee.id == employee_id,
                                                       Employee.organization_id == membership.organization_id))
    if not employee:
        fail(404, "employee_not_found", "Employee was not found")
    rows = (await db.execute(select(PayrollItem, PayrollRun, PayrollPeriod)
        .join(PayrollRun, PayrollRun.id == PayrollItem.run_id)
        .join(PayrollPeriod, PayrollPeriod.id == PayrollRun.period_id)
        .where(PayrollItem.organization_id == membership.organization_id,
               PayrollItem.employee_id == employee_id, PayrollRun.status.in_(["finalized", "paid"]))
        .order_by(PayrollPeriod.period_start.desc()))).all()
    return [{"id": str(item.id), "run_id": str(run.id), "period_name": period.name,
             "period_start": period.period_start, "period_end": period.period_end,
             "pay_date": period.pay_date, "net_pay": item.net_pay} for item, run, period in rows]


@router.get("/my-payslips")
async def my_payslips(membership=Depends(require_permission("payroll.payslip.self")),
                      user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    employee = await db.scalar(select(Employee).where(Employee.organization_id == membership.organization_id,
                                                       Employee.user_id == user.id))
    if not employee:
        return []
    return await employee_payslips(employee.id, membership, db)


@router.get("/my-payslips/{item_id}/view", response_class=HTMLResponse)
async def view_my_payslip(item_id: uuid.UUID, membership=Depends(require_permission("payroll.payslip.self")),
                          user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    employee = await db.scalar(select(Employee).where(Employee.organization_id == membership.organization_id,
                                                       Employee.user_id == user.id))
    if not employee:
        fail(404, "payslip_not_found", "Payslip was not found")
    item = await db.scalar(select(PayrollItem).join(PayrollRun, PayrollRun.id == PayrollItem.run_id).where(
        PayrollItem.id == item_id, PayrollItem.organization_id == membership.organization_id,
        PayrollItem.employee_id == employee.id, PayrollRun.status.in_(["finalized", "paid"])))
    if not item:
        fail(404, "payslip_not_found", "Payslip was not found")
    return HTMLResponse(_payslip_html(item), headers={"Content-Disposition": "inline"})


def _payslip_html(item: PayrollItem) -> str:
    snapshot = item.snapshot
    line_rows = "".join(
        f"<tr><td>{escape(str(line.get('name', '')))}</td><td>{escape(str(line.get('amount', '0.00')))}</td></tr>"
        for line in snapshot.get("lines", []) if line.get("kind") != "employer_contribution")
    employer_rows = "".join(
        f"<tr><td>{escape(str(line.get('name', '')))}</td><td>{escape(str(line.get('amount', '0.00')))}</td></tr>"
        for line in snapshot.get("lines", []) if line.get("kind") == "employer_contribution")
    return f"""<!doctype html><html><head><title>Payslip</title><meta charset="utf-8">
    <style>body{{font:14px Arial,sans-serif;color:#172033;max-width:820px;margin:36px auto;padding:24px}}
    h1{{margin-bottom:4px}}.sub{{color:#52627a}}table{{width:100%;border-collapse:collapse;margin:16px 0}}
    th,td{{padding:9px;border-bottom:1px solid #d9e0e9;text-align:left}}td:last-child,th:last-child{{text-align:right}}
    .total{{font-weight:700;background:#f1f5f9}}@media print{{body{{margin:0;max-width:none}}}}</style></head><body>
    <h1>Salary payslip</h1><div class="sub">PKR · {escape(str(snapshot.get('period_name', 'Payroll period')))}</div>
    <h2>{escape(str(snapshot.get('employee_name', 'Employee')))}</h2>
    <p>Employee no: {escape(str(snapshot.get('employee_number', '')))} · Province: {escape(str(snapshot.get('province', '')))}</p>
    <table><thead><tr><th>Earnings and deductions</th><th>PKR</th></tr></thead><tbody>{line_rows}
    <tr><td>Income tax</td><td>{item.income_tax}</td></tr>
    <tr><td>Employee statutory contributions</td><td>{item.employee_statutory}</td></tr>
    <tr class="total"><td>Gross earnings</td><td>{item.gross_earnings}</td></tr>
    <tr class="total"><td>Reimbursements</td><td>{item.reimbursements}</td></tr>
    <tr class="total"><td>Net payable</td><td>{item.net_pay}</td></tr></tbody></table>
    <h3>Employer contributions (informational)</h3><table><tbody>{employer_rows}
    <tr class="total"><td>Total employer contributions</td><td>{item.employer_statutory}</td></tr></tbody></table>
    <button onclick="window.print()">Print / Save as PDF</button></body></html>"""


async def _scoped_payroll_item(db: AsyncSession, organization_id: uuid.UUID, item_id: uuid.UUID) -> PayrollItem:
    item = await db.scalar(select(PayrollItem).join(PayrollRun, PayrollRun.id == PayrollItem.run_id).where(
        PayrollItem.id == item_id, PayrollItem.organization_id == organization_id,
        PayrollRun.status.in_(["finalized", "paid"])))
    if not item:
        fail(404, "payslip_not_found", "Payslip was not found")
    return item


def _payslip_pdf(item: PayrollItem) -> bytes:
    output = BytesIO()
    doc = SimpleDocTemplate(output, pagesize=letter, title="Salary payslip")
    styles = getSampleStyleSheet()
    snapshot = item.snapshot
    flow = [Paragraph("Salary payslip", styles["Title"]),
            Paragraph(f"{escape(str(snapshot.get('employee_name', 'Employee')))} · Employee no. {escape(str(snapshot.get('employee_number', '')))}", styles["Normal"]),
            Paragraph(f"{escape(str(snapshot.get('period_name', 'Payroll period')))} · Province: {escape(str(snapshot.get('province', '')))} · PKR", styles["Normal"]),
            Spacer(1, 12)]
    data = [["Pay item", "Amount (PKR)"]]
    for line in snapshot.get("lines", []):
        data.append([str(line.get("name", "")), str(line.get("amount", "0.00"))])
    data.extend([["Income tax", str(item.income_tax)], ["Employee statutory", str(item.employee_statutory)],
                 ["Gross earnings", str(item.gross_earnings)], ["Reimbursements", str(item.reimbursements)],
                 ["Net payable", str(item.net_pay)], ["Employer contributions (informational)", str(item.employer_statutory)]])
    table = Table(data, colWidths=[380, 140], repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#17365D")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
        ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#CBD5E1")),
        ("PADDING", (0, 0), (-1, -1), 8),
    ]))
    flow.append(table)
    doc.build(flow)
    return output.getvalue()


@router.get("/my-payslips/{item_id}/pdf")
async def my_payslip_pdf(item_id: uuid.UUID, membership=Depends(require_permission("payroll.payslip.self")),
                         user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    employee = await db.scalar(select(Employee.id).where(
        Employee.organization_id == membership.organization_id, Employee.user_id == user.id))
    if not employee:
        fail(404, "payslip_not_found", "Payslip was not found")
    item = await db.scalar(select(PayrollItem).join(PayrollRun, PayrollRun.id == PayrollItem.run_id).where(
        PayrollItem.id == item_id, PayrollItem.organization_id == membership.organization_id,
        PayrollItem.employee_id == employee, PayrollRun.status.in_(["finalized", "paid"])))
    if not item:
        fail(404, "payslip_not_found", "Payslip was not found")
    return Response(_payslip_pdf(item), media_type="application/pdf",
                    headers={"Content-Disposition": f"attachment; filename=payslip-{item.id}.pdf"})


@router.get("/payslips/{item_id}/pdf")
async def hr_payslip_pdf(item_id: uuid.UUID, membership=Depends(require_permission("payroll.read")),
                         db: AsyncSession = Depends(get_db)):
    item = await _scoped_payroll_item(db, membership.organization_id, item_id)
    return Response(_payslip_pdf(item), media_type="application/pdf",
                    headers={"Content-Disposition": f"attachment; filename=payslip-{item.id}.pdf"})


@router.get("/runs/{run_id}/register.csv")
async def payroll_register_csv(run_id: uuid.UUID, membership=Depends(require_permission("payroll.read")),
                               db: AsyncSession = Depends(get_db)):
    run = await scoped_run(db, membership.organization_id, run_id)
    items = (await db.scalars(select(PayrollItem).where(PayrollItem.organization_id == membership.organization_id,
                                                       PayrollItem.run_id == run.id))).all()
    stream = io.StringIO(); writer = csv.writer(stream)
    writer.writerow(["employee_number", "employee_name", "province", "gross_earnings_pkr", "taxable_income_pkr",
                     "income_tax_pkr", "employee_statutory_pkr", "employer_statutory_pkr", "other_deductions_pkr",
                     "reimbursements_pkr", "net_pay_pkr", "employer_cost_pkr"])
    for item in items:
        snap = item.snapshot
        writer.writerow([snap.get("employee_number"), snap.get("employee_name"), snap.get("province"),
                         item.gross_earnings, item.taxable_income, item.income_tax, item.employee_statutory,
                         item.employer_statutory, item.other_deductions, item.reimbursements, item.net_pay, item.employer_cost])
    stream.seek(0)
    return StreamingResponse(iter([stream.getvalue()]), media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=payroll-{run.id}.csv"})


REPORT_HEADERS = {
    "tax": ["employee_number", "employee_name", "tax_year", "taxable_income_pkr", "income_tax_pkr", "tax_source"],
    "eobi": ["employee_number", "employee_name", "province", "wage_base_pkr", "employer_pkr", "employee_pkr", "source_reference"],
    "provincial": ["employee_number", "employee_name", "province", "scheme", "wage_base_pkr", "employer_pkr", "employee_pkr", "source_reference"],
    "employer-cost": ["employee_number", "employee_name", "gross_pkr", "employer_statutory_pkr", "employer_component_pkr", "total_employer_cost_pkr"],
    "loan-recovery": ["employee_number", "employee_name", "loan_id", "loan_type", "recovery_pkr"],
    "minimum-wage": ["employee_number", "employee_name", "province", "basis", "configured_minimum_pkr", "calculated_wage_pkr", "source_reference", "verification_status"],
    "department": ["department_name", "employee_count", "gross_pkr", "total_deductions_pkr", "net_pay_pkr",
                   "employer_contributions_pkr", "total_employer_cost_pkr"],
    "branch": ["branch_name", "employee_count", "gross_pkr", "total_deductions_pkr", "net_pay_pkr",
               "employer_contributions_pkr", "total_employer_cost_pkr"],
}


def payroll_report_rows(report_type: str, items: list[PayrollItem]) -> list[list]:
    if report_type in {"department", "branch"}:
        name_key = "department_name" if report_type == "department" else "branch_name"
        id_key = "department_id" if report_type == "department" else "branch_id"
        groups: dict[tuple[str | None, str], dict] = {}
        for item in items:
            snapshot = item.snapshot
            key = (snapshot.get(id_key), snapshot.get(name_key) or "Unassigned")
            totals = groups.setdefault(key, {"count": 0, "gross": Decimal("0"), "deductions": Decimal("0"),
                "net": Decimal("0"), "employer_contributions": Decimal("0"), "employer_cost": Decimal("0")})
            totals["count"] += 1
            totals["gross"] += Decimal(item.gross_earnings)
            totals["deductions"] += Decimal(item.income_tax) + Decimal(item.employee_statutory) + Decimal(item.other_deductions)
            totals["net"] += Decimal(item.net_pay)
            totals["employer_contributions"] += Decimal(item.employer_cost) - Decimal(item.gross_earnings)
            totals["employer_cost"] += Decimal(item.employer_cost)
        return [[name, values["count"], values["gross"], values["deductions"], values["net"],
                 values["employer_contributions"], values["employer_cost"]]
                for (_, name), values in sorted(groups.items(), key=lambda group: group[0][1].casefold())]
    rows: list[list] = []
    for item in items:
        snapshot = item.snapshot
        base = [snapshot.get("employee_number"), snapshot.get("employee_name")]
        if report_type == "tax":
            policy = snapshot.get("calculation_policy", {})
            rows.append(base + [policy.get("tax_year"), item.taxable_income, item.income_tax,
                                policy.get("tax_reference")])
        elif report_type in {"eobi", "provincial"}:
            for rule in snapshot.get("statutory_rules", []):
                is_eobi = rule.get("scheme", "").upper() == "EOBI"
                if (report_type == "eobi") != is_eobi:
                    continue
                row = base + [rule.get("province")]
                if report_type == "provincial":
                    row.append(rule.get("scheme"))
                rows.append(row + [rule.get("wage_base"), rule.get("employer"), rule.get("employee"),
                                   rule.get("source_reference")])
        elif report_type == "employer-cost":
            employer_components = sum((Decimal(str(line.get("amount", "0"))) for line in snapshot.get("lines", [])
                                       if line.get("kind") == "employer_contribution"), Decimal("0"))
            rows.append(base + [item.gross_earnings, item.employer_statutory, money(employer_components), item.employer_cost])
        elif report_type == "loan-recovery":
            for loan in snapshot.get("loan_lines", []):
                rows.append(base + [loan.get("loan_id"), loan.get("loan_type"), loan.get("amount")])
        elif report_type == "minimum-wage":
            for rule in snapshot.get("minimum_wage_rules", []):
                rows.append(base + [rule.get("province"), rule.get("wage_basis"), rule.get("applicable_minimum"),
                                    rule.get("statutory_wage"), rule.get("source_reference"),
                                    rule.get("verification_status")])
    return rows


@router.get("/runs/{run_id}/register.xlsx")
async def payroll_register_xlsx(run_id: uuid.UUID, membership=Depends(require_permission("payroll.read")),
                                db: AsyncSession = Depends(get_db)):
    run = await scoped_run(db, membership.organization_id, run_id)
    items = (await db.scalars(select(PayrollItem).where(
        PayrollItem.organization_id == membership.organization_id, PayrollItem.run_id == run.id
    ).order_by(PayrollItem.employee_id))).all()
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Payroll register"
    headers = ["employee_number", "employee_name", "province", "gross_earnings_pkr", "taxable_income_pkr",
               "income_tax_pkr", "employee_statutory_pkr", "employer_statutory_pkr", "other_deductions_pkr",
               "reimbursements_pkr", "net_pay_pkr", "employer_cost_pkr"]
    sheet.append(headers)
    for item in items:
        snap = item.snapshot
        sheet.append([snap.get("employee_number"), snap.get("employee_name"), snap.get("province"),
                      item.gross_earnings, item.taxable_income, item.income_tax, item.employee_statutory,
                      item.employer_statutory, item.other_deductions, item.reimbursements, item.net_pay, item.employer_cost])
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    for column in sheet.columns:
        letter = column[0].column_letter
        sheet.column_dimensions[letter].width = min(34, max(14, max(len(str(cell.value or "")) for cell in column) + 2))
    output = BytesIO()
    workbook.save(output)
    return Response(output.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename=payroll-{run.id}.xlsx"})


@router.get("/runs/{run_id}/reports/{report_type}.csv")
async def payroll_report_csv(run_id: uuid.UUID, report_type: str,
                             membership=Depends(require_permission("payroll.read")),
                             db: AsyncSession = Depends(get_db)):
    if report_type not in REPORT_HEADERS:
        fail(404, "report_not_found", "Payroll report was not found")
    run = await scoped_run(db, membership.organization_id, run_id)
    items = (await db.scalars(select(PayrollItem).where(
        PayrollItem.organization_id == membership.organization_id, PayrollItem.run_id == run.id
    ).order_by(PayrollItem.employee_id))).all()
    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow(REPORT_HEADERS[report_type])
    writer.writerows(payroll_report_rows(report_type, items))
    return StreamingResponse(iter([stream.getvalue()]), media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=payroll-{report_type}-{run.id}.csv"})

