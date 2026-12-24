import asyncio
import calendar
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from celery.utils.log import get_task_logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.workforce import active_attendance_policy, current_shift, shift_window
from app.celery_app import celery_app
from app.core.config import settings
from app.models import (AttendanceEvent, AttendanceRecord, AuditLog, Employee, EmployeeLeaveBalance,
                        LeaveLedgerEntry, LeavePolicy, Organization, OrganizationSetting, WorkforceTaskRun)
from app.services.workforce import accrue_leave_period, carry_forward_leave_year

logger = get_task_logger(__name__)


def _month_offset(value: date, months: int) -> date:
    index = value.year * 12 + value.month - 1 + months
    year, month0 = divmod(index, 12)
    month = month0 + 1
    return date(year, month, min(value.day, calendar.monthrange(year, month)[1]))


async def _organization_timezone(db, org_id):
    setting = await db.scalar(select(OrganizationSetting).where(
        OrganizationSetting.organization_id == org_id, OrganizationSetting.key == "timezone"))
    if setting:
        value = setting.value
        name = value.get("timezone_name") if isinstance(value, dict) else value
        if isinstance(name, str):
            try:
                return ZoneInfo(name)
            except Exception:
                logger.warning("Invalid timezone configured for organization %s; using UTC", org_id)
    return timezone.utc


async def _expire_leave(db, org_id, now_local: datetime) -> int:
    policies = list((await db.scalars(select(LeavePolicy).where(
        LeavePolicy.organization_id == org_id, LeavePolicy.is_active.is_(True),
        LeavePolicy.expiry_months.is_not(None)))).all())
    created = 0
    today = now_local.date()
    for policy in policies:
        rows = list((await db.scalars(select(LeaveLedgerEntry).where(
            LeaveLedgerEntry.organization_id == org_id, LeaveLedgerEntry.leave_type_id == policy.leave_type_id)
            .order_by(LeaveLedgerEntry.employee_id, LeaveLedgerEntry.created_at, LeaveLedgerEntry.id))).all())
        by_employee = {}
        for row in rows:
            by_employee.setdefault(row.employee_id, []).append(row)
        for employee_id, ledger in by_employee.items():
            lots = []
            for entry in ledger:
                amount = Decimal(entry.amount)
                if amount > 0:
                    maturity = _month_offset(entry.created_at.date(), policy.expiry_months)
                    lots.append([entry, amount, maturity <= today])
                elif amount < 0 and entry.entry_type in {"consumption", "adjustment", "expiry"}:
                    remaining = -amount
                    for lot in lots:
                        used = min(lot[1], remaining)
                        lot[1] -= used
                        remaining -= used
                        if remaining <= 0:
                            break
            for source, remaining, matured in lots:
                if not matured or source.entry_type not in {"accrual", "carry_forward"}:
                    continue
                if remaining <= 0:
                    continue
                key = f"expiry:{source.id}"
                exists = await db.scalar(select(LeaveLedgerEntry.id).where(
                    LeaveLedgerEntry.organization_id == org_id, LeaveLedgerEntry.idempotency_key == key))
                if exists:
                    continue
                employee = await db.scalar(select(Employee).where(Employee.id == employee_id,
                                                                    Employee.organization_id == org_id).with_for_update())
                balance_year = source.created_at.year
                if source.entry_type == "carry_forward":
                    balance_year = source.created_at.year
                balance = await db.scalar(select(EmployeeLeaveBalance).where(
                    EmployeeLeaveBalance.organization_id == org_id,
                    EmployeeLeaveBalance.employee_id == employee_id,
                    EmployeeLeaveBalance.leave_type_id == policy.leave_type_id,
                    EmployeeLeaveBalance.leave_year == balance_year).with_for_update())
                if not employee or not balance:
                    continue
                applied = min(remaining, Decimal(balance.balance_cache))
                if applied <= 0:
                    continue
                balance.balance_cache = Decimal(balance.balance_cache) - applied
                db.add(LeaveLedgerEntry(organization_id=org_id, employee_id=employee_id,
                                        leave_type_id=policy.leave_type_id, entry_type="expiry", amount=-applied,
                                        balance_after=balance.balance_cache, idempotency_key=key,
                                        reason=f"Expired credit {source.id}; policy age {policy.expiry_months} months"))
                created += 1
    return created


async def _reconcile_attendance(db, org_id, now):
    records = list((await db.scalars(select(AttendanceRecord).where(
        AttendanceRecord.organization_id == org_id,
        AttendanceRecord.work_date >= now.date() - timedelta(days=3),
        AttendanceRecord.work_date <= now.date(), AttendanceRecord.first_check_in.is_not(None),
        AttendanceRecord.last_check_out.is_(None)).with_for_update())).all())
    reconciled = 0
    for record in records:
        events = list((await db.scalars(select(AttendanceEvent).where(
            AttendanceEvent.organization_id == org_id,
            AttendanceEvent.attendance_record_id == record.id).order_by(AttendanceEvent.occurred_at))).all())
        opened = False
        for event in events:
            if event.event_type in {"check_in", "correction_check_in"}:
                opened = True
            elif event.event_type in {"check_out", "correction_check_out"}:
                opened = False
        if not opened:
            continue
        employee = await db.scalar(select(Employee).where(Employee.id == record.employee_id,
                                                            Employee.organization_id == org_id))
        if not employee:
            continue
        policy = await active_attendance_policy(db, org_id, employee, record.work_date)
        shift = await current_shift(db, org_id, employee, record.work_date)
        _, scheduled_end = shift_window(record.work_date, shift, policy)
        grace = shift.grace_minutes if shift else policy.grace_minutes
        if now < scheduled_end + timedelta(minutes=grace):
            continue
        reconciled += 1
        if not record.is_missing_checkout or record.status != "incomplete":
            record.is_missing_checkout = True
            record.status = "incomplete"
            db.add(AuditLog(organization_id=org_id, actor_user_id=None, action="attendance.missing_checkout.reconciled",
                            resource_type="attendance_record", resource_id=str(record.id),
                            details={"work_date": record.work_date.isoformat(), "events_preserved": True}))
    return reconciled


async def _run_org_task(task_name, org_id, period_key, processor):
    engine = create_async_engine(settings.database_url, pool_pre_ping=True)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    now = datetime.now(timezone.utc)
    run_id = None
    try:
        async with factory() as db:
            await db.scalar(select(Organization.id).where(Organization.id == org_id).with_for_update())
            run = await db.scalar(select(WorkforceTaskRun).where(
                WorkforceTaskRun.organization_id == org_id, WorkforceTaskRun.task_name == task_name,
                WorkforceTaskRun.period_key == period_key).with_for_update())
            if run and run.status == "completed":
                return {"skipped": True, "processed_count": run.processed_count}
            if run and run.status == "running" and run.started_at.replace(tzinfo=timezone.utc) > now - timedelta(hours=1):
                return {"skipped": True, "reason": "already_running"}
            if not run:
                run = WorkforceTaskRun(organization_id=org_id, task_name=task_name, period_key=period_key,
                                       status="running", started_at=now)
                db.add(run)
                await db.flush()
            else:
                run.status = "running"
                run.started_at = now
                run.error_summary = None
            run_id = run.id
            await db.commit()
        async with factory() as db:
            result = await processor(db, org_id)
            run = await db.scalar(select(WorkforceTaskRun).where(WorkforceTaskRun.id == run_id).with_for_update())
            run.status = "completed"
            run.processed_count = int(result or 0)
            run.failure_count = 0
            run.completed_at = datetime.now(timezone.utc)
            await db.commit()
            return {"skipped": False, "processed_count": int(result or 0)}
    except Exception as error:
        logger.exception("Workforce scheduled task %s failed for org %s", task_name, org_id)
        if run_id:
            try:
                async with factory() as db:
                    run = await db.scalar(select(WorkforceTaskRun).where(WorkforceTaskRun.id == run_id).with_for_update())
                    if run:
                        run.status = "failed"
                        run.failure_count += 1
                        run.error_summary = f"{type(error).__name__}: {error}"[:2000]
                        run.completed_at = datetime.now(timezone.utc)
                        await db.commit()
            except Exception:
                logger.exception("Could not persist workforce task failure")
        raise
    finally:
        await engine.dispose()


async def _organizations():
    engine = create_async_engine(settings.database_url, pool_pre_ping=True)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            return list((await db.scalars(select(Organization.id).where(Organization.status == "active"))).all())
    finally:
        await engine.dispose()


async def _with_engine(processor):
    org_ids = await _organizations()
    results = []
    for org_id in org_ids:
        engine = create_async_engine(settings.database_url, pool_pre_ping=True)
        try:
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                zone = await _organization_timezone(db, org_id)
            local_now = datetime.now(timezone.utc).astimezone(zone)
        finally:
            await engine.dispose()
        period_key = local_now.strftime("%Y-%m-%d")
        results.append(await _run_org_task(processor.__name__, org_id, period_key,
                                           lambda db, tenant_id: processor(db, tenant_id, local_now)))
    return results


async def _accrual_for_org(db, org_id, local_now):
    # Current and preceding period make runs recoverable after a missed Beat window.
    periods = [(local_now.year, local_now.month)]
    previous = local_now.date().replace(day=1) - timedelta(days=1)
    periods.append((previous.year, previous.month))
    total = 0
    for year, month in periods:
        total += await accrue_leave_period(db, org_id, year, month)
    if local_now.month == 1:
        total += await accrue_leave_period(db, org_id, local_now.year, None)
    return total


async def _carry_and_expiry_for_org(db, org_id, local_now):
    carried = await carry_forward_leave_year(db, org_id, local_now.year)
    expired = await _expire_leave(db, org_id, local_now)
    return carried + expired


async def _missing_checkout_for_org(db, org_id, local_now):
    return await _reconcile_attendance(db, org_id, local_now.astimezone(timezone.utc))


@celery_app.task(name="app.tasks.workforce.run_scheduled_accrual", autoretry_for=(Exception,), retry_backoff=True,
                 retry_kwargs={"max_retries": 5})
def run_scheduled_accrual():
    return asyncio.run(_with_engine(_accrual_for_org))


@celery_app.task(name="app.tasks.workforce.run_scheduled_carry_forward", autoretry_for=(Exception,), retry_backoff=True,
                 retry_kwargs={"max_retries": 5})
def run_scheduled_carry_forward():
    return asyncio.run(_with_engine(_carry_and_expiry_for_org))


@celery_app.task(name="app.tasks.workforce.reconcile_missing_checkouts", autoretry_for=(Exception,), retry_backoff=True,
                 retry_kwargs={"max_retries": 5})
def reconcile_missing_checkouts():
    return asyncio.run(_with_engine(_missing_checkout_for_org))
