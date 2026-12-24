import calendar
from datetime import date
from decimal import Decimal
import uuid

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Employee, EmployeeLeaveBalance, LeaveLedgerEntry, LeavePolicy, LeavePolicyAssignment


async def _balance(db: AsyncSession, org_id: uuid.UUID, employee_id: uuid.UUID,
                   leave_type_id: uuid.UUID, year: int) -> EmployeeLeaveBalance:
    row = await db.scalar(select(EmployeeLeaveBalance).where(
        EmployeeLeaveBalance.organization_id == org_id,
        EmployeeLeaveBalance.employee_id == employee_id,
        EmployeeLeaveBalance.leave_type_id == leave_type_id,
        EmployeeLeaveBalance.leave_year == year).with_for_update())
    if row:
        return row
    row = EmployeeLeaveBalance(organization_id=org_id, employee_id=employee_id,
                               leave_type_id=leave_type_id, leave_year=year,
                               balance_cache=Decimal("0"))
    db.add(row)
    await db.flush()
    return row


async def _add_ledger(db: AsyncSession, org_id: uuid.UUID, employee_id: uuid.UUID,
                      policy: LeavePolicy, year: int, amount: Decimal, entry_type: str,
                      key: str, reason: str) -> bool:
    # Locking the employee serializes even a missing balance-row insert on PostgreSQL.
    employee = await db.scalar(select(Employee.id).where(Employee.id == employee_id,
                                                          Employee.organization_id == org_id).with_for_update())
    if not employee:
        return False
    exists = await db.scalar(select(LeaveLedgerEntry.id).where(LeaveLedgerEntry.organization_id == org_id,
                                                                LeaveLedgerEntry.idempotency_key == key))
    if exists:
        return False
    balance = await _balance(db, org_id, employee_id, policy.leave_type_id, year)
    applied = amount
    if amount > 0 and policy.maximum_balance is not None:
        applied = max(Decimal("0"), min(amount, Decimal(policy.maximum_balance) - Decimal(balance.balance_cache)))
    next_balance = Decimal(balance.balance_cache) + applied
    if next_balance < 0 and not policy.allow_overdraft:
        applied = -Decimal(balance.balance_cache)
        next_balance = Decimal("0")
    balance.balance_cache = next_balance
    db.add(LeaveLedgerEntry(organization_id=org_id, employee_id=employee_id,
                            leave_type_id=policy.leave_type_id, entry_type=entry_type,
                            amount=applied, balance_after=next_balance, idempotency_key=key,
                            reason=reason))
    await db.flush()
    return True


async def accrue_leave_period(db: AsyncSession, org_id: uuid.UUID, year: int,
                              month: int | None) -> int:
    period_end = date(year, month, calendar.monthrange(year, month)[1]) if month else date(year, 12, 31)
    policies = list((await db.scalars(select(LeavePolicy).where(
        LeavePolicy.organization_id == org_id, LeavePolicy.is_active.is_(True),
        LeavePolicy.accrual_frequency != "none", LeavePolicy.effective_from <= period_end,
        or_(LeavePolicy.effective_until.is_(None), LeavePolicy.effective_until >= period_end)))).all())
    created = 0
    for policy in policies:
        if policy.accrual_frequency == "monthly" and month is None:
            continue
        assignments = list((await db.scalars(select(LeavePolicyAssignment).where(
            LeavePolicyAssignment.organization_id == org_id, LeavePolicyAssignment.policy_id == policy.id,
            LeavePolicyAssignment.effective_from <= period_end,
            or_(LeavePolicyAssignment.effective_until.is_(None), LeavePolicyAssignment.effective_until >= period_end)))).all())
        employee_query = select(Employee).where(Employee.organization_id == org_id,
                                                 Employee.archived_at.is_(None),
                                                 Employee.joining_date <= period_end)
        if assignments:
            ids = set()
            for assignment in assignments:
                if assignment.employee_id:
                    ids.add(assignment.employee_id)
                if assignment.department_id:
                    ids.update((await db.scalars(select(Employee.id).where(
                        Employee.organization_id == org_id, Employee.department_id == assignment.department_id,
                        Employee.archived_at.is_(None)))).all())
                if assignment.branch_id:
                    ids.update((await db.scalars(select(Employee.id).where(
                        Employee.organization_id == org_id, Employee.branch_id == assignment.branch_id,
                        Employee.archived_at.is_(None)))).all())
            if not ids:
                continue
            employee_query = employee_query.where(Employee.id.in_(ids))
        employees = list((await db.scalars(employee_query.order_by(Employee.id).with_for_update())).all())
        amount = Decimal(policy.annual_entitlement) / Decimal(12) if policy.accrual_frequency == "monthly" else Decimal(policy.annual_entitlement)
        period_key = f"{year}-{month:02d}" if month else str(year)
        for employee in employees:
            created += await _add_ledger(db, org_id, employee.id, policy, year, amount, "accrual",
                                         f"accrual:{policy.id}:{employee.id}:{period_key}",
                                         f"Accrual {period_key}")
    return created


async def carry_forward_leave_year(db: AsyncSession, org_id: uuid.UUID, year: int) -> int:
    prior_end = date(year - 1, 12, 31)
    policies = list((await db.scalars(select(LeavePolicy).where(
        LeavePolicy.organization_id == org_id, LeavePolicy.is_active.is_(True),
        LeavePolicy.carry_forward_limit > 0, LeavePolicy.effective_from <= prior_end,
        or_(LeavePolicy.effective_until.is_(None), LeavePolicy.effective_until >= prior_end)))).all())
    created = 0
    for policy in policies:
        balances = list((await db.scalars(select(EmployeeLeaveBalance).where(
            EmployeeLeaveBalance.organization_id == org_id,
            EmployeeLeaveBalance.leave_type_id == policy.leave_type_id,
            EmployeeLeaveBalance.leave_year == year - 1).order_by(EmployeeLeaveBalance.employee_id))).all())
        for previous in balances:
            amount = min(max(Decimal("0"), Decimal(previous.balance_cache)), Decimal(policy.carry_forward_limit))
            created += await _add_ledger(db, org_id, previous.employee_id, policy, year, amount,
                                         "carry_forward", f"carry:{policy.id}:{previous.employee_id}:{year}",
                                         f"Carry-forward from {year - 1}")
    return created
