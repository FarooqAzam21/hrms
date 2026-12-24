import csv
import io
import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import active_membership, current_user, require_permission
from app.database.session import get_db
from app.models import (AttendanceCorrectionApproval, AttendanceCorrectionRequest, AttendanceDevice,
                        AttendanceEvent, AttendancePolicy, AttendanceRecord, AttendanceSource, AuditLog,
                        Branch, Department, Employee, EmployeeLeaveBalance, Holiday, HolidayCalendar,
                        LeaveApproval, LeaveLedgerEntry, LeavePolicy, LeavePolicyAssignment, LeaveRequest,
                        LeaveType, Membership, Organization, OvertimeApproval, OvertimePolicy, OvertimeRecord,
                        Permission, RolePermission, Shift, ShiftAssignment, ShiftSchedule, User, UserRole,
                        WeeklyOffPolicy, WorkforceTaskRun)
from app.schemas.workforce import (AttendancePolicyCreate, CorrectionCreate, DecisionInput, HolidayCalendarCreate,
                                   HolidayCreate, LeaveBalanceAdjustment, LeavePolicyAssignmentCreate,
                                   LeavePolicyCreate, LeaveRequestCreate, LeaveTypeCreate, OvertimePolicyCreate,
                                   OvertimeRequestCreate, ShiftAssignmentCreate, ShiftCreate, WeeklyOffCreate)
from app.services.workforce import accrue_leave_period, carry_forward_leave_year

router = APIRouter(tags=["attendance", "shifts", "leave", "overtime"])


@router.get("/workforce/scope-options")
async def workforce_scope_options(membership=Depends(active_membership), user: User = Depends(current_user),
                                  db: AsyncSession = Depends(get_db)):
    authorized = any([await has_permission(db, membership.id, key) for key in
                      ("shifts.assign", "leave.policy.manage", "leave.manage")])
    if not authorized:
        fail(403, "permission_denied", "Workforce assignment access is required")
    employees = (await db.scalars(select(Employee).where(Employee.organization_id == membership.organization_id,
                                                          Employee.archived_at.is_(None)).order_by(Employee.last_name, Employee.first_name).limit(1000))).all()
    branches = (await db.scalars(select(Branch).where(Branch.organization_id == membership.organization_id,
                                                       Branch.is_active.is_(True)).order_by(Branch.name))).all()
    departments = (await db.scalars(select(Department).where(Department.organization_id == membership.organization_id)
                                    .order_by(Department.name))).all()
    return {"employees": [{"id": row.id, "name": f"{row.first_name} {row.last_name}", "employee_number": row.employee_number} for row in employees],
            "branches": [{"id": row.id, "name": row.name} for row in branches],
            "departments": [{"id": row.id, "name": row.name} for row in departments]}


@router.get("/workforce/task-runs")
async def workforce_task_runs(membership=Depends(active_membership), user: User = Depends(current_user),
                              db: AsyncSession = Depends(get_db)):
    authorized = await has_permission(db, membership.id, "leave.manage") or await has_permission(db, membership.id, "attendance.manage")
    if not authorized:
        fail(403, "permission_denied", "Workforce task monitoring access is required")
    return (await db.scalars(select(WorkforceTaskRun).where(
        WorkforceTaskRun.organization_id == membership.organization_id)
        .order_by(WorkforceTaskRun.started_at.desc()).limit(200))).all()


def fail(status: int, code: str, message: str):
    raise HTTPException(status, detail={"code": code, "message": message})


def ensure_zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        fail(422, "invalid_timezone", "Use a valid IANA timezone name")


def as_utc(value: datetime) -> datetime:
    """SQLite drops timezone metadata for DateTime(timezone=True); treat stored values as UTC."""
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


async def employee_for_user(db: AsyncSession, org_id: uuid.UUID, user: User) -> Employee:
    employee = await db.scalar(select(Employee).where(Employee.organization_id == org_id,
                                                       Employee.user_id == user.id,
                                                       Employee.archived_at.is_(None)))
    if not employee:
        fail(403, "employee_account_required", "A linked active employee profile is required")
    return employee


async def scoped_employee(db: AsyncSession, org_id: uuid.UUID, employee_id: uuid.UUID) -> Employee:
    item = await db.scalar(select(Employee).where(Employee.organization_id == org_id,
                                                   Employee.id == employee_id,
                                                   Employee.archived_at.is_(None)))
    if not item:
        fail(404, "employee_not_found", "Employee not found")
    return item


async def audit(db: AsyncSession, org_id: uuid.UUID, user: User, action: str,
                resource_type: str, resource_id: uuid.UUID, details: dict | None = None):
    db.add(AuditLog(organization_id=org_id, actor_user_id=user.id, action=action,
                    resource_type=resource_type, resource_id=str(resource_id), details=details or {}))


async def has_permission(db: AsyncSession, membership_id: uuid.UUID, key: str) -> bool:
    result = await db.scalar(select(UserRole.id).join(RolePermission, RolePermission.role_id == UserRole.role_id)
                             .join(Permission, Permission.id == RolePermission.permission_id)
                             .where(UserRole.membership_id == membership_id, Permission.key == key).limit(1))
    return result is not None


async def active_attendance_policy(db: AsyncSession, org_id: uuid.UUID, employee: Employee, on_date: date) -> AttendancePolicy:
    conditions = [and_(AttendancePolicy.employee_id.is_(None), AttendancePolicy.branch_id.is_(None),
                       AttendancePolicy.department_id.is_(None)),
                  and_(AttendancePolicy.branch_id == employee.branch_id, AttendancePolicy.branch_id.is_not(None)),
                  and_(AttendancePolicy.department_id == employee.department_id, AttendancePolicy.department_id.is_not(None)),
                  AttendancePolicy.employee_id == employee.id]
    policy = await db.scalar(select(AttendancePolicy).where(AttendancePolicy.organization_id == org_id,
                                                            AttendancePolicy.is_active.is_(True),
                                                            AttendancePolicy.effective_from <= on_date,
                                                            or_(AttendancePolicy.effective_until.is_(None), AttendancePolicy.effective_until >= on_date),
                                                            or_(*conditions))
                             .order_by(AttendancePolicy.employee_id.is_not(None).desc(),
                                       AttendancePolicy.department_id.is_not(None).desc(),
                                       AttendancePolicy.branch_id.is_not(None).desc(),
                                       AttendancePolicy.effective_from.desc()))
    if not policy:
        fail(409, "attendance_policy_missing", "Configure an active attendance policy for this employee before recording attendance")
    ensure_zone(policy.timezone_name)
    return policy


async def current_shift(db: AsyncSession, org_id: uuid.UUID, employee: Employee, on_date: date) -> Shift | None:
    assignments = list((await db.scalars(select(ShiftAssignment).where(
        ShiftAssignment.organization_id == org_id,
        ShiftAssignment.effective_from <= on_date,
        or_(ShiftAssignment.effective_until.is_(None), ShiftAssignment.effective_until >= on_date),
        or_(ShiftAssignment.employee_id == employee.id,
            and_(ShiftAssignment.employee_id.is_(None), ShiftAssignment.department_id == employee.department_id),
            and_(ShiftAssignment.employee_id.is_(None), ShiftAssignment.department_id.is_(None),
                 ShiftAssignment.branch_id == employee.branch_id))
    ).order_by(ShiftAssignment.employee_id.is_not(None).desc(),
               ShiftAssignment.department_id.is_not(None).desc(), ShiftAssignment.effective_from.desc()))).all())
    if not assignments:
        return None
    assignment = assignments[0]
    scheduled_shift_id = await db.scalar(select(ShiftSchedule.shift_id).where(
        ShiftSchedule.organization_id == org_id, ShiftSchedule.assignment_id == assignment.id,
        ShiftSchedule.effective_date == on_date))
    shift_id = scheduled_shift_id or assignment.shift_id
    return await db.scalar(select(Shift).where(Shift.id == shift_id, Shift.organization_id == org_id,
                                                Shift.is_active.is_(True)))


async def attendance_day_for_now(db: AsyncSession, org_id: uuid.UUID, employee: Employee, now: datetime):
    policy = await active_attendance_policy(db, org_id, employee, now.astimezone(timezone.utc).date())
    zone = ensure_zone(policy.timezone_name)
    local_now = now.astimezone(zone)
    work_date = local_now.date() - timedelta(days=1) if local_now.timetz().replace(tzinfo=None) < policy.cutoff_local_time else local_now.date()
    shift = await current_shift(db, org_id, employee, work_date)
    # A currently open overnight shift belongs to its local start date, including after midnight.
    if shift and shift.overnight and local_now.timetz().replace(tzinfo=None) < shift.end_time:
        previous = await db.scalar(select(AttendanceRecord).where(AttendanceRecord.organization_id == org_id,
                                                                    AttendanceRecord.employee_id == employee.id,
                                                                    AttendanceRecord.work_date == local_now.date() - timedelta(days=1)))
        if previous and previous.is_missing_checkout:
            return previous.work_date, policy, shift
    return work_date, policy, shift


async def get_or_create_record(db: AsyncSession, org_id: uuid.UUID, employee: Employee,
                               work_date: date, policy: AttendancePolicy, shift: Shift | None) -> AttendanceRecord:
    record = await db.scalar(select(AttendanceRecord).where(AttendanceRecord.organization_id == org_id,
                                                             AttendanceRecord.employee_id == employee.id,
                                                             AttendanceRecord.work_date == work_date).with_for_update())
    if not record:
        record = AttendanceRecord(organization_id=org_id, employee_id=employee.id, work_date=work_date,
                                  timezone_name=policy.timezone_name, shift_id=shift.id if shift else None,
                                  source="web")
        db.add(record)
        await db.flush()
    return record


def shift_window(work_date: date, shift: Shift | None, policy: AttendancePolicy):
    zone_name = shift.timezone_name if shift else policy.timezone_name
    zone = ensure_zone(zone_name)
    start_time = shift.start_time if shift else policy.start_time
    end_time = shift.end_time if shift else policy.end_time
    end_day = work_date + timedelta(days=1) if (shift.overnight if shift else end_time <= start_time) else work_date
    return (datetime.combine(work_date, start_time, tzinfo=zone).astimezone(timezone.utc),
            datetime.combine(end_day, end_time, tzinfo=zone).astimezone(timezone.utc))


async def recalculate_attendance(db: AsyncSession, record: AttendanceRecord, policy: AttendancePolicy,
                                 shift: Shift | None):
    events = list((await db.scalars(select(AttendanceEvent).where(
        AttendanceEvent.organization_id == record.organization_id,
        AttendanceEvent.attendance_record_id == record.id).order_by(AttendanceEvent.occurred_at, AttendanceEvent.created_at))).all())
    if not events:
        return
    checkins = []
    breaks = []
    active_start = None
    break_start = None
    break_total = 0
    total = 0
    for event in events:
        kind = event.event_type
        if kind in {"check_in", "correction_check_in"}:
            if active_start is None:
                active_start = as_utc(event.occurred_at)
                checkins.append(as_utc(event.occurred_at))
        elif kind in {"check_out", "correction_check_out"} and active_start is not None:
            total += max(0, int((as_utc(event.occurred_at) - active_start).total_seconds() // 60))
            active_start = None
        elif kind == "break_start" and active_start is not None and break_start is None:
            break_start = as_utc(event.occurred_at)
        elif kind == "break_end" and break_start is not None:
            break_total += max(0, int((as_utc(event.occurred_at) - break_start).total_seconds() // 60))
            break_start = None
    record.first_check_in = checkins[0] if checkins else None
    record.last_check_out = next((event.occurred_at for event in reversed(events)
                                  if event.event_type in {"check_out", "correction_check_out"}), None)
    if record.last_check_out:
        record.last_check_out = as_utc(record.last_check_out)
    record.is_missing_checkout = active_start is not None
    record.worked_minutes = max(0, total - break_total)
    record.break_minutes = break_total
    record.source = events[0].source
    start_at, end_at = shift_window(record.work_date, shift, policy)
    record.shift_id = shift.id if shift else None
    if record.first_check_in:
        record.first_check_in = as_utc(record.first_check_in)
        late = max(0, int((record.first_check_in - start_at).total_seconds() // 60) - (shift.grace_minutes if shift else policy.grace_minutes))
        record.late_minutes = late if late > policy.late_threshold_minutes else 0
    if record.last_check_out and record.last_check_out < end_at:
        early = int((end_at - record.last_check_out).total_seconds() // 60)
        record.early_departure_minutes = early if early > policy.early_threshold_minutes else 0
    if record.is_missing_checkout:
        record.status = "incomplete"
    elif record.worked_minutes < policy.minimum_minutes:
        record.status = "absent"
    elif record.worked_minutes < policy.half_day_minutes:
        record.status = "half_day"
    elif record.late_minutes:
        record.status = "late"
    else:
        record.status = "present" if record.worked_minutes >= policy.full_day_minutes else "half_day"


async def create_attendance_event(db: AsyncSession, org_id: uuid.UUID, employee: Employee, actor: User,
                                  event_type: str, source: str = "web", occurred_at: datetime | None = None,
                                  correction_id: uuid.UUID | None = None):
    now = occurred_at or datetime.now(timezone.utc)
    if now.tzinfo is None:
        fail(422, "timezone_required", "Attendance events must include a timezone")
    employee = await db.scalar(select(Employee).where(Employee.id == employee.id,
                                                       Employee.organization_id == org_id,
                                                       Employee.archived_at.is_(None)).with_for_update())
    on_date, policy, shift = await attendance_day_for_now(db, org_id, employee, now)
    if on_date.weekday() not in policy.working_days:
        fail(409, "non_working_day", "Attendance cannot be recorded on a policy weekly day off")
    record = await get_or_create_record(db, org_id, employee, on_date, policy, shift)
    events = list((await db.scalars(select(AttendanceEvent).where(AttendanceEvent.organization_id == org_id,
                                                                    AttendanceEvent.attendance_record_id == record.id)
                                    .order_by(AttendanceEvent.occurred_at).with_for_update())).all())
    open_session = False
    on_break = False
    for event in events:
        if event.event_type in {"check_in", "correction_check_in"}: open_session, on_break = True, False
        elif event.event_type in {"check_out", "correction_check_out"}: open_session, on_break = False, False
        elif event.event_type == "break_start": on_break = True
        elif event.event_type == "break_end": on_break = False
    expected = {"check_in": not open_session, "check_out": open_session and not on_break,
                "break_start": open_session and not on_break, "break_end": open_session and on_break}
    if event_type not in expected or not expected[event_type]:
        fail(409, "invalid_attendance_transition", "That attendance action is not valid for the current event sequence")
    last_event = events[-1] if events else None
    if last_event and as_utc(now) <= as_utc(last_event.occurred_at):
        fail(409, "attendance_time_order", "Attendance event time must be after the previous event")
    event = AttendanceEvent(organization_id=org_id, employee_id=employee.id, attendance_record_id=record.id,
                            shift_id=shift.id if shift else None, event_type=event_type, occurred_at=now,
                            source=source, actor_user_id=actor.id, correction_request_id=correction_id)
    db.add(event)
    await db.flush()
    await recalculate_attendance(db, record, policy, shift)
    await audit(db, org_id, actor, f"attendance.{event_type}", "attendance_record", record.id,
                {"employee_id": str(employee.id), "event_id": str(event.id)})
    return record


@router.get("/attendance/policies")
async def list_attendance_policies(membership=Depends(require_permission("attendance.policy.manage")),
                                   db: AsyncSession = Depends(get_db)):
    return (await db.scalars(select(AttendancePolicy).where(AttendancePolicy.organization_id == membership.organization_id)
                             .order_by(AttendancePolicy.effective_from.desc()))).all()


@router.post("/attendance/policies", status_code=201)
async def create_attendance_policy(payload: AttendancePolicyCreate,
                                   membership=Depends(require_permission("attendance.policy.manage")),
                                   user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    ensure_zone(payload.timezone_name)
    for key, model in (("branch_id", Branch), ("department_id", Department), ("employee_id", Employee)):
        value = getattr(payload, key)
        if value and not await db.scalar(select(model.id).where(model.id == value, model.organization_id == membership.organization_id)):
            fail(404, "scope_not_found", f"{key.replace('_id', '').capitalize()} not found in this organization")
    item = AttendancePolicy(organization_id=membership.organization_id, **payload.model_dump())
    db.add(item)
    await db.flush()
    await audit(db, membership.organization_id, user, "attendance.policy.created", "attendance_policy", item.id)
    await db.commit()
    await db.refresh(item)
    return item


@router.post("/attendance/me/check-in")
async def check_in(membership=Depends(require_permission("attendance.check_in")), user: User = Depends(current_user),
                   db: AsyncSession = Depends(get_db)):
    employee = await employee_for_user(db, membership.organization_id, user)
    record = await create_attendance_event(db, membership.organization_id, employee, user, "check_in")
    await db.commit()
    await db.refresh(record)
    return record


@router.post("/attendance/me/check-out")
async def check_out(membership=Depends(require_permission("attendance.check_out")), user: User = Depends(current_user),
                    db: AsyncSession = Depends(get_db)):
    employee = await employee_for_user(db, membership.organization_id, user)
    record = await create_attendance_event(db, membership.organization_id, employee, user, "check_out")
    await db.commit()
    await db.refresh(record)
    return record


@router.post("/attendance/me/break-start")
async def break_start(membership=Depends(require_permission("attendance.check_in")), user: User = Depends(current_user),
                      db: AsyncSession = Depends(get_db)):
    employee = await employee_for_user(db, membership.organization_id, user)
    record = await create_attendance_event(db, membership.organization_id, employee, user, "break_start")
    await db.commit()
    await db.refresh(record)
    return record


@router.post("/attendance/me/break-end")
async def break_end(membership=Depends(require_permission("attendance.check_in")), user: User = Depends(current_user),
                    db: AsyncSession = Depends(get_db)):
    employee = await employee_for_user(db, membership.organization_id, user)
    record = await create_attendance_event(db, membership.organization_id, employee, user, "break_end")
    await db.commit()
    await db.refresh(record)
    return record


@router.get("/attendance/me/today")
async def my_attendance_today(membership=Depends(require_permission("attendance.check_in")), user: User = Depends(current_user),
                              db: AsyncSession = Depends(get_db)):
    employee = await employee_for_user(db, membership.organization_id, user)
    policy = await active_attendance_policy(db, membership.organization_id, employee, date.today())
    local_date = datetime.now(timezone.utc).astimezone(ensure_zone(policy.timezone_name)).date()
    return await db.scalar(select(AttendanceRecord).where(AttendanceRecord.organization_id == membership.organization_id,
                                                            AttendanceRecord.employee_id == employee.id,
                                                            AttendanceRecord.work_date.in_([local_date, local_date - timedelta(days=1)])
                                                            ).order_by(AttendanceRecord.work_date.desc()))


@router.get("/attendance/records")
async def list_attendance_records(start_date: date | None = None, end_date: date | None = None,
                                  employee_id: uuid.UUID | None = None, branch_id: uuid.UUID | None = None,
                                  department_id: uuid.UUID | None = None, status: str | None = None,
                                  page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200),
                                  membership=Depends(require_permission("attendance.view")), db: AsyncSession = Depends(get_db)):
    query = select(AttendanceRecord).join(Employee, and_(Employee.id == AttendanceRecord.employee_id,
                                                          Employee.organization_id == AttendanceRecord.organization_id))
    query = query.where(AttendanceRecord.organization_id == membership.organization_id,
                        Employee.organization_id == membership.organization_id, Employee.archived_at.is_(None))
    if start_date: query = query.where(AttendanceRecord.work_date >= start_date)
    if end_date: query = query.where(AttendanceRecord.work_date <= end_date)
    if employee_id: query = query.where(AttendanceRecord.employee_id == employee_id)
    if branch_id: query = query.where(Employee.branch_id == branch_id)
    if department_id: query = query.where(Employee.department_id == department_id)
    if status: query = query.where(AttendanceRecord.status == status)
    count = await db.scalar(select(func.count()).select_from(query.subquery())) or 0
    items = list((await db.scalars(query.order_by(AttendanceRecord.work_date.desc(), AttendanceRecord.created_at.desc())
                                   .offset((page - 1) * page_size).limit(page_size))).all())
    names = {employee.id: f"{employee.first_name} {employee.last_name}" for employee in (await db.scalars(
        select(Employee).where(Employee.organization_id == membership.organization_id,
                               Employee.id.in_({item.employee_id for item in items})))).all()} if items else {}
    return {"items": [{**{key: getattr(item, key) for key in ("id", "employee_id", "work_date", "timezone_name", "first_check_in",
                                                               "last_check_out", "worked_minutes", "break_minutes", "late_minutes",
                                                               "early_departure_minutes", "status", "is_missing_checkout", "shift_id")},
                       "employee_name": names.get(item.employee_id)} for item in items],
            "total": count, "page": page, "page_size": page_size}


@router.get("/attendance/summary")
async def attendance_summary(start_date: date, end_date: date, department_id: uuid.UUID | None = None,
                             branch_id: uuid.UUID | None = None, membership=Depends(require_permission("attendance.view")),
                             db: AsyncSession = Depends(get_db)):
    if end_date < start_date or (end_date - start_date).days > 366:
        fail(422, "invalid_date_range", "Summary range must be valid and no longer than one year")
    query = select(AttendanceRecord.status, func.count(AttendanceRecord.id), func.sum(AttendanceRecord.worked_minutes)).join(
        Employee, Employee.id == AttendanceRecord.employee_id).where(
        AttendanceRecord.organization_id == membership.organization_id,
        AttendanceRecord.work_date >= start_date, AttendanceRecord.work_date <= end_date,
        Employee.organization_id == membership.organization_id)
    if branch_id: query = query.where(Employee.branch_id == branch_id)
    if department_id: query = query.where(Employee.department_id == department_id)
    rows = (await db.execute(query.group_by(AttendanceRecord.status))).all()
    return {"start_date": start_date, "end_date": end_date,
            "totals": {status: {"days": int(count), "worked_minutes": int(minutes or 0)} for status, count, minutes in rows}}


@router.get("/attendance/export")
async def export_attendance(start_date: date, end_date: date,
                            membership=Depends(require_permission("attendance.view")), db: AsyncSession = Depends(get_db)):
    result = await list_attendance_records(start_date=start_date, end_date=end_date, employee_id=None, branch_id=None,
                                           department_id=None, status=None, page=1, page_size=200,
                                           membership=membership, db=db)
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["employee", "work_date", "timezone", "check_in_utc", "check_out_utc", "worked_minutes", "break_minutes",
                     "late_minutes", "early_departure_minutes", "status", "missing_checkout"])
    for row in result["items"]:
        writer.writerow([row["employee_name"], row["work_date"], row["timezone_name"], row["first_check_in"], row["last_check_out"],
                         row["worked_minutes"], row["break_minutes"], row["late_minutes"], row["early_departure_minutes"],
                         row["status"], row["is_missing_checkout"]])
    return StreamingResponse(iter([output.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=attendance-report.csv"})


@router.post("/attendance/corrections", status_code=201)
async def create_correction(payload: CorrectionCreate, membership=Depends(require_permission("attendance.correct")),
                            user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    employee = await employee_for_user(db, membership.organization_id, user)
    record = await db.scalar(select(AttendanceRecord).where(AttendanceRecord.organization_id == membership.organization_id,
                                                             AttendanceRecord.employee_id == employee.id,
                                                             AttendanceRecord.work_date == payload.work_date))
    item = AttendanceCorrectionRequest(organization_id=membership.organization_id, employee_id=employee.id,
                                       attendance_record_id=record.id if record else None,
                                       correction_type=payload.correction_type,
                                       proposed_check_in=payload.proposed_check_in.astimezone(timezone.utc) if payload.proposed_check_in else None,
                                       proposed_check_out=payload.proposed_check_out.astimezone(timezone.utc) if payload.proposed_check_out else None,
                                       reason=payload.reason, requested_by=user.id)
    db.add(item)
    await db.flush()
    await audit(db, membership.organization_id, user, "attendance.correction.requested", "attendance_correction", item.id)
    await db.commit()
    await db.refresh(item)
    return item


@router.get("/attendance/corrections")
async def list_corrections(membership=Depends(require_permission("attendance.view")), db: AsyncSession = Depends(get_db)):
    return (await db.scalars(select(AttendanceCorrectionRequest).where(
        AttendanceCorrectionRequest.organization_id == membership.organization_id)
        .order_by(AttendanceCorrectionRequest.created_at.desc()).limit(200))).all()


@router.post("/attendance/corrections/{request_id}/decision")
async def decide_correction(request_id: uuid.UUID, payload: DecisionInput,
                            membership=Depends(require_permission("attendance.approve")), user: User = Depends(current_user),
                            db: AsyncSession = Depends(get_db)):
    item = await db.scalar(select(AttendanceCorrectionRequest).where(
        AttendanceCorrectionRequest.id == request_id,
        AttendanceCorrectionRequest.organization_id == membership.organization_id).with_for_update())
    if not item: fail(404, "correction_not_found", "Attendance correction request not found")
    if item.status != "pending": fail(409, "correction_already_decided", "This correction request is no longer pending")
    decision = AttendanceCorrectionApproval(organization_id=membership.organization_id, request_id=item.id,
                                            approver_user_id=user.id, action=payload.action, reason=payload.reason)
    db.add(decision)
    item.status = "approved" if payload.action == "approve" else "rejected"
    if payload.action == "approve":
        employee = await scoped_employee(db, membership.organization_id, item.employee_id)
        policy = await active_attendance_policy(db, membership.organization_id, employee, item.proposed_check_in.date() if item.proposed_check_in else item.proposed_check_out.date())
        work_date, _, shift = await attendance_day_for_now(db, membership.organization_id, employee,
                                                           item.proposed_check_in or item.proposed_check_out)
        record = await get_or_create_record(db, membership.organization_id, employee, work_date, policy, shift)
        item.attendance_record_id = record.id
        if item.proposed_check_in:
            db.add(AttendanceEvent(organization_id=membership.organization_id, employee_id=employee.id,
                                   attendance_record_id=record.id, shift_id=shift.id if shift else None,
                                   event_type="correction_check_in", occurred_at=item.proposed_check_in,
                                   source="correction", actor_user_id=user.id, correction_request_id=item.id))
        if item.proposed_check_out:
            db.add(AttendanceEvent(organization_id=membership.organization_id, employee_id=employee.id,
                                   attendance_record_id=record.id, shift_id=shift.id if shift else None,
                                   event_type="correction_check_out", occurred_at=item.proposed_check_out,
                                   source="correction", actor_user_id=user.id, correction_request_id=item.id))
        await db.flush()
        await recalculate_attendance(db, record, policy, shift)
    await audit(db, membership.organization_id, user, f"attendance.correction.{payload.action}",
                "attendance_correction", item.id, {"reason": payload.reason})
    await db.commit()
    await db.refresh(item)
    return item


@router.post("/attendance/sources", status_code=201)
async def create_attendance_source(name: str = Query(min_length=2, max_length=100),
                                   source_type: str = Query(pattern="^(web|mobile|terminal|import|api)$"),
                                   membership=Depends(require_permission("attendance.policy.manage")),
                                   db: AsyncSession = Depends(get_db)):
    item = AttendanceSource(organization_id=membership.organization_id, name=name.strip(), source_type=source_type)
    db.add(item)
    try: await db.commit()
    except IntegrityError:
        await db.rollback(); fail(409, "attendance_source_exists", "Attendance source already exists")
    await db.refresh(item)
    return item


@router.post("/attendance/devices", status_code=201)
async def create_attendance_device(name: str = Query(min_length=2, max_length=120),
                                   device_type: str = Query(pattern="^(terminal|mobile|api)$"),
                                   branch_id: uuid.UUID | None = None,
                                   membership=Depends(require_permission("attendance.policy.manage")),
                                   db: AsyncSession = Depends(get_db)):
    if branch_id and not await db.scalar(select(Branch.id).where(Branch.id == branch_id,
                                                   Branch.organization_id == membership.organization_id)):
        fail(404, "branch_not_found", "Branch not found in this organization")
    item = AttendanceDevice(organization_id=membership.organization_id, name=name.strip(),
                            device_type=device_type, branch_id=branch_id)
    db.add(item)
    await db.commit()
    await db.refresh(item)
    return item


@router.get("/shifts")
async def list_shifts(membership=Depends(require_permission("shifts.view")), db: AsyncSession = Depends(get_db)):
    return (await db.scalars(select(Shift).where(Shift.organization_id == membership.organization_id)
                             .order_by(Shift.name))).all()


@router.post("/shifts", status_code=201)
async def create_shift(payload: ShiftCreate, membership=Depends(require_permission("shifts.create")),
                       user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    ensure_zone(payload.timezone_name)
    item = Shift(organization_id=membership.organization_id, **payload.model_dump())
    db.add(item)
    try:
        await db.flush()
        await audit(db, membership.organization_id, user, "shift.created", "shift", item.id)
        await db.commit()
    except IntegrityError:
        await db.rollback(); fail(409, "shift_code_exists", "Shift code already exists in this organization")
    await db.refresh(item)
    return item


@router.patch("/shifts/{shift_id}")
async def update_shift(shift_id: uuid.UUID, payload: ShiftCreate,
                       membership=Depends(require_permission("shifts.update")), user: User = Depends(current_user),
                       db: AsyncSession = Depends(get_db)):
    item = await db.scalar(select(Shift).where(Shift.id == shift_id, Shift.organization_id == membership.organization_id))
    if not item: fail(404, "shift_not_found", "Shift not found")
    ensure_zone(payload.timezone_name)
    for key, value in payload.model_dump().items(): setattr(item, key, value)
    await audit(db, membership.organization_id, user, "shift.updated", "shift", item.id)
    try: await db.commit()
    except IntegrityError:
        await db.rollback(); fail(409, "shift_code_exists", "Shift code already exists in this organization")
    await db.refresh(item)
    return item


@router.post("/shifts/{shift_id}/archive")
async def archive_shift(shift_id: uuid.UUID, membership=Depends(require_permission("shifts.update")),
                        user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    item = await db.scalar(select(Shift).where(Shift.id == shift_id, Shift.organization_id == membership.organization_id))
    if not item: fail(404, "shift_not_found", "Shift not found")
    item.is_active = False
    await audit(db, membership.organization_id, user, "shift.archived", "shift", item.id)
    await db.commit()
    return {"id": item.id, "is_active": False}


@router.post("/shifts/assignments", status_code=201)
async def assign_shift(payload: ShiftAssignmentCreate, membership=Depends(require_permission("shifts.assign")),
                       user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    await db.scalar(select(Organization.id).where(Organization.id == membership.organization_id).with_for_update())
    shift = await db.scalar(select(Shift).where(Shift.id == payload.shift_id,
                                                 Shift.organization_id == membership.organization_id,
                                                 Shift.is_active.is_(True)))
    if not shift: fail(404, "shift_not_found", "Active shift not found")
    scope_model = Employee if payload.employee_id else Branch if payload.branch_id else Department
    scope_id = payload.employee_id or payload.branch_id or payload.department_id
    if not await db.scalar(select(scope_model.id).where(scope_model.id == scope_id,
                                                         scope_model.organization_id == membership.organization_id)):
        fail(404, "assignment_scope_not_found", "Shift assignment scope not found in this organization")
    overlap_conditions = [ShiftAssignment.employee_id == payload.employee_id] if payload.employee_id else [
        ShiftAssignment.branch_id == payload.branch_id] if payload.branch_id else [ShiftAssignment.department_id == payload.department_id]
    overlap = await db.scalar(select(ShiftAssignment.id).where(
        ShiftAssignment.organization_id == membership.organization_id, *overlap_conditions,
        ShiftAssignment.effective_from <= (payload.effective_until or date.max),
        or_(ShiftAssignment.effective_until.is_(None), ShiftAssignment.effective_until >= payload.effective_from)))
    if overlap: fail(409, "shift_assignment_conflict", "An active shift assignment overlaps these dates")
    item = ShiftAssignment(organization_id=membership.organization_id, **payload.model_dump())
    db.add(item)
    await db.flush()
    await audit(db, membership.organization_id, user, "shift.assigned", "shift_assignment", item.id)
    await db.commit()
    await db.refresh(item)
    return item


@router.patch("/shifts/assignments/{assignment_id}")
async def update_shift_assignment(assignment_id: uuid.UUID, payload: ShiftAssignmentCreate,
                                  membership=Depends(require_permission("shifts.assign")), user: User = Depends(current_user),
                                  db: AsyncSession = Depends(get_db)):
    await db.scalar(select(Organization.id).where(Organization.id == membership.organization_id).with_for_update())
    item = await db.scalar(select(ShiftAssignment).where(ShiftAssignment.id == assignment_id,
                                                          ShiftAssignment.organization_id == membership.organization_id).with_for_update())
    if not item: fail(404, "shift_assignment_not_found", "Shift assignment not found")
    if not await db.scalar(select(Shift.id).where(Shift.id == payload.shift_id,
                                                   Shift.organization_id == membership.organization_id,
                                                   Shift.is_active.is_(True))):
        fail(404, "shift_not_found", "Active shift not found")
    scope_model = Employee if payload.employee_id else Branch if payload.branch_id else Department
    scope_id = payload.employee_id or payload.branch_id or payload.department_id
    if not await db.scalar(select(scope_model.id).where(scope_model.id == scope_id,
                                                         scope_model.organization_id == membership.organization_id)):
        fail(404, "assignment_scope_not_found", "Shift assignment scope not found in this organization")
    scope_column = (ShiftAssignment.employee_id if payload.employee_id else
                    ShiftAssignment.branch_id if payload.branch_id else ShiftAssignment.department_id)
    overlap = await db.scalar(select(ShiftAssignment.id).where(
        ShiftAssignment.organization_id == membership.organization_id, scope_column == scope_id,
        ShiftAssignment.id != item.id, ShiftAssignment.effective_from <= (payload.effective_until or date.max),
        or_(ShiftAssignment.effective_until.is_(None), ShiftAssignment.effective_until >= payload.effective_from)))
    if overlap: fail(409, "shift_assignment_conflict", "An active shift assignment overlaps these dates")
    for key, value in payload.model_dump().items(): setattr(item, key, value)
    await audit(db, membership.organization_id, user, "shift.assignment.updated", "shift_assignment", item.id)
    await db.commit()
    await db.refresh(item)
    return item


@router.get("/shifts/assignments")
async def list_shift_assignments(start_date: date | None = None, end_date: date | None = None,
                                 membership=Depends(require_permission("shifts.view")), db: AsyncSession = Depends(get_db)):
    query = select(ShiftAssignment).where(ShiftAssignment.organization_id == membership.organization_id)
    if start_date: query = query.where(or_(ShiftAssignment.effective_until.is_(None), ShiftAssignment.effective_until >= start_date))
    if end_date: query = query.where(ShiftAssignment.effective_from <= end_date)
    return (await db.scalars(query.order_by(ShiftAssignment.effective_from.desc()).limit(500))).all()


@router.post("/shifts/assignments/{assignment_id}/schedule")
async def set_shift_schedule(assignment_id: uuid.UUID, effective_date: date, shift_id: uuid.UUID,
                             membership=Depends(require_permission("shifts.assign")), db: AsyncSession = Depends(get_db)):
    assignment = await db.scalar(select(ShiftAssignment).where(ShiftAssignment.id == assignment_id,
                                                                ShiftAssignment.organization_id == membership.organization_id))
    shift = await db.scalar(select(Shift).where(Shift.id == shift_id, Shift.organization_id == membership.organization_id,
                                                Shift.is_active.is_(True)))
    if not assignment or not shift: fail(404, "schedule_target_not_found", "Assignment or active shift not found")
    if effective_date < assignment.effective_from or (assignment.effective_until and effective_date > assignment.effective_until):
        fail(422, "schedule_outside_assignment", "Schedule date must fall within the assignment period")
    item = await db.scalar(select(ShiftSchedule).where(ShiftSchedule.assignment_id == assignment.id,
                                                        ShiftSchedule.effective_date == effective_date))
    if item: item.shift_id = shift.id
    else:
        item = ShiftSchedule(organization_id=membership.organization_id, assignment_id=assignment.id,
                             effective_date=effective_date, shift_id=shift.id)
        db.add(item)
    await db.commit()
    await db.refresh(item)
    return item


@router.post("/shifts/weekly-offs", status_code=201)
async def create_weekly_off(payload: WeeklyOffCreate,
                            membership=Depends(require_permission("shifts.assign")), db: AsyncSession = Depends(get_db)):
    if len(set(payload.weekdays)) != len(payload.weekdays) or any(day not in range(7) for day in payload.weekdays):
        fail(422, "invalid_weekdays", "Weekdays must be unique values from 0 to 6")
    item = WeeklyOffPolicy(organization_id=membership.organization_id, **payload.model_dump())
    db.add(item)
    await db.commit()
    await db.refresh(item)
    return item


@router.get("/shifts/calendar")
async def shift_calendar(start_date: date, end_date: date,
                         membership=Depends(require_permission("shifts.view")), db: AsyncSession = Depends(get_db)):
    if end_date < start_date or (end_date - start_date).days > 93: fail(422, "invalid_date_range", "Shift calendar range cannot exceed 93 days")
    assignments = (await db.scalars(select(ShiftAssignment).where(
        ShiftAssignment.organization_id == membership.organization_id,
        ShiftAssignment.effective_from <= end_date,
        or_(ShiftAssignment.effective_until.is_(None), ShiftAssignment.effective_until >= start_date)))).all()
    ids = [item.id for item in assignments]
    schedules = (await db.scalars(select(ShiftSchedule).where(ShiftSchedule.organization_id == membership.organization_id,
                                                               ShiftSchedule.assignment_id.in_(ids),
                                                               ShiftSchedule.effective_date >= start_date,
                                                               ShiftSchedule.effective_date <= end_date))).all() if ids else []
    return {"assignments": assignments, "schedules": schedules}


@router.post("/holidays/calendars", status_code=201)
async def create_holiday_calendar(payload: HolidayCalendarCreate,
                                  membership=Depends(require_permission("shifts.create")), db: AsyncSession = Depends(get_db)):
    ensure_zone(payload.timezone_name)
    if payload.branch_id and not await db.scalar(select(Branch.id).where(Branch.id == payload.branch_id,
                                                                          Branch.organization_id == membership.organization_id)):
        fail(404, "branch_not_found", "Branch not found in this organization")
    item = HolidayCalendar(organization_id=membership.organization_id, **payload.model_dump())
    db.add(item)
    await db.commit()
    await db.refresh(item)
    return item


@router.post("/holidays/calendars/{calendar_id}/holidays", status_code=201)
async def add_holiday(calendar_id: uuid.UUID, payload: HolidayCreate,
                      membership=Depends(require_permission("shifts.update")), db: AsyncSession = Depends(get_db)):
    calendar = await db.scalar(select(HolidayCalendar).where(HolidayCalendar.id == calendar_id,
                                                              HolidayCalendar.organization_id == membership.organization_id))
    if not calendar: fail(404, "calendar_not_found", "Holiday calendar not found")
    item = Holiday(organization_id=membership.organization_id, calendar_id=calendar.id, **payload.model_dump())
    db.add(item)
    await db.commit()
    await db.refresh(item)
    return item


@router.get("/holidays")
async def list_holidays(start_date: date, end_date: date, branch_id: uuid.UUID | None = None,
                        membership=Depends(require_permission("shifts.view")), db: AsyncSession = Depends(get_db)):
    query = select(Holiday).join(HolidayCalendar, and_(HolidayCalendar.id == Holiday.calendar_id,
                                                        HolidayCalendar.organization_id == Holiday.organization_id)).where(
        Holiday.organization_id == membership.organization_id, Holiday.is_active.is_(True),
        HolidayCalendar.is_active.is_(True),
        or_(Holiday.holiday_date.between(start_date, end_date),
            and_(Holiday.recurrence == "yearly", func.extract("month", Holiday.holiday_date) >= start_date.month,
                 func.extract("month", Holiday.holiday_date) <= end_date.month)),
        or_(HolidayCalendar.branch_id.is_(None), HolidayCalendar.branch_id == branch_id) if branch_id else HolidayCalendar.branch_id.is_(None))
    return (await db.scalars(query.order_by(Holiday.holiday_date))).all()


@router.get("/attendance/daily-summary")
async def attendance_daily_summary(work_date: date, branch_id: uuid.UUID | None = None,
                                   department_id: uuid.UUID | None = None,
                                   membership=Depends(require_permission("attendance.view")), db: AsyncSession = Depends(get_db)):
    employee_query = select(Employee).where(Employee.organization_id == membership.organization_id,
                                             Employee.archived_at.is_(None))
    if branch_id: employee_query = employee_query.where(Employee.branch_id == branch_id)
    if department_id: employee_query = employee_query.where(Employee.department_id == department_id)
    employees = list((await db.scalars(employee_query.order_by(Employee.last_name, Employee.first_name))).all())
    records = {item.employee_id: item for item in (await db.scalars(select(AttendanceRecord).where(
        AttendanceRecord.organization_id == membership.organization_id, AttendanceRecord.work_date == work_date,
        AttendanceRecord.employee_id.in_({employee.id for employee in employees})))).all()} if employees else {}
    output = []
    for employee in employees:
        record = records.get(employee.id)
        if record:
            status = record.status
        else:
            policy = await active_attendance_policy(db, membership.organization_id, employee, work_date)
            shift = await current_shift(db, membership.organization_id, employee, work_date)
            weekly = await db.scalar(select(WeeklyOffPolicy).where(
                WeeklyOffPolicy.organization_id == membership.organization_id,
                WeeklyOffPolicy.effective_from <= work_date,
                or_(WeeklyOffPolicy.effective_until.is_(None), WeeklyOffPolicy.effective_until >= work_date),
                or_(WeeklyOffPolicy.employee_id == employee.id,
                    WeeklyOffPolicy.department_id == employee.department_id,
                    WeeklyOffPolicy.branch_id == employee.branch_id,
                    and_(WeeklyOffPolicy.employee_id.is_(None), WeeklyOffPolicy.department_id.is_(None), WeeklyOffPolicy.branch_id.is_(None)))
            ).order_by(WeeklyOffPolicy.employee_id.is_not(None).desc(), WeeklyOffPolicy.department_id.is_not(None).desc(),
                       WeeklyOffPolicy.branch_id.is_not(None).desc()))
            days_off = set(weekly.weekdays if weekly else [day for day in range(7) if day not in policy.working_days])
            calendar_ids = list((await db.scalars(select(HolidayCalendar.id).where(
                HolidayCalendar.organization_id == membership.organization_id, HolidayCalendar.is_active.is_(True),
                or_(HolidayCalendar.branch_id.is_(None), HolidayCalendar.branch_id == employee.branch_id)))).all())
            holiday = await db.scalar(select(Holiday.id).where(Holiday.organization_id == membership.organization_id,
                                                                 Holiday.calendar_id.in_(calendar_ids), Holiday.is_active.is_(True),
                                                                 or_(Holiday.holiday_date == work_date,
                                                                     and_(Holiday.recurrence == "yearly",
                                                                          func.extract("month", Holiday.holiday_date) == work_date.month,
                                                                          func.extract("day", Holiday.holiday_date) == work_date.day)))) if calendar_ids else None
            status = "holiday" if holiday else "weekly_off" if work_date.weekday() in days_off else "absent"
        output.append({"employee_id": employee.id, "employee_name": f"{employee.first_name} {employee.last_name}",
                       "department_id": employee.department_id, "branch_id": employee.branch_id,
                       "record": record, "status": status})
    return {"work_date": work_date, "items": output,
            "totals": {status: sum(row["status"] == status for row in output)
                       for status in {row["status"] for row in output}}}


async def active_leave_policy(db: AsyncSession, org_id: uuid.UUID, employee: Employee,
                              leave_type_id: uuid.UUID, on_date: date):
    policies = list((await db.scalars(select(LeavePolicy).where(
        LeavePolicy.organization_id == org_id, LeavePolicy.leave_type_id == leave_type_id,
        LeavePolicy.is_active.is_(True), LeavePolicy.effective_from <= on_date,
        or_(LeavePolicy.effective_until.is_(None), LeavePolicy.effective_until >= on_date)
    ).order_by(LeavePolicy.effective_from.desc()).with_for_update())).all())
    for policy in policies:
        assignment_query = select(LeavePolicyAssignment).where(
            LeavePolicyAssignment.organization_id == org_id, LeavePolicyAssignment.policy_id == policy.id,
            LeavePolicyAssignment.effective_from <= on_date,
            or_(LeavePolicyAssignment.effective_until.is_(None), LeavePolicyAssignment.effective_until >= on_date),
            or_(LeavePolicyAssignment.employee_id == employee.id,
                and_(LeavePolicyAssignment.employee_id.is_(None),
                     LeavePolicyAssignment.department_id == employee.department_id,
                     LeavePolicyAssignment.department_id.is_not(None)),
                and_(LeavePolicyAssignment.employee_id.is_(None), LeavePolicyAssignment.department_id.is_(None),
                     LeavePolicyAssignment.branch_id == employee.branch_id,
                     LeavePolicyAssignment.branch_id.is_not(None)))
        ).order_by(LeavePolicyAssignment.employee_id.is_not(None).desc(),
                   LeavePolicyAssignment.department_id.is_not(None).desc())
        assignments = list((await db.scalars(assignment_query)).all())
        if assignments: return policy
        any_assignment = await db.scalar(select(LeavePolicyAssignment.id).where(
            LeavePolicyAssignment.organization_id == org_id, LeavePolicyAssignment.policy_id == policy.id,
            LeavePolicyAssignment.effective_from <= on_date,
            or_(LeavePolicyAssignment.effective_until.is_(None), LeavePolicyAssignment.effective_until >= on_date)))
        if not any_assignment: return policy
    fail(409, "leave_policy_missing", "No active leave policy applies to this employee and leave type")


async def balance_row(db: AsyncSession, org_id: uuid.UUID, employee_id: uuid.UUID,
                      leave_type_id: uuid.UUID, year: int, lock: bool = True):
    query = select(EmployeeLeaveBalance).where(EmployeeLeaveBalance.organization_id == org_id,
                                                EmployeeLeaveBalance.employee_id == employee_id,
                                                EmployeeLeaveBalance.leave_type_id == leave_type_id,
                                                EmployeeLeaveBalance.leave_year == year)
    if lock: query = query.with_for_update()
    item = await db.scalar(query)
    if item: return item
    item = EmployeeLeaveBalance(organization_id=org_id, employee_id=employee_id,
                               leave_type_id=leave_type_id, leave_year=year, balance_cache=Decimal("0"))
    db.add(item)
    await db.flush()
    return item


async def ledger_change(db: AsyncSession, org_id: uuid.UUID, employee_id: uuid.UUID, leave_type_id: uuid.UUID,
                        year: int, amount: Decimal, entry_type: str, key: str, reason: str | None,
                        actor_id: uuid.UUID | None, request_id: uuid.UUID | None = None,
                        allow_overdraft: bool = False):
    employee = await db.scalar(select(Employee.id).where(Employee.id == employee_id,
                                                          Employee.organization_id == org_id).with_for_update())
    if not employee:
        fail(404, "employee_not_found", "Employee not found in this organization")
    existing = await db.scalar(select(LeaveLedgerEntry).where(LeaveLedgerEntry.idempotency_key == key))
    if existing: return existing
    balance = await balance_row(db, org_id, employee_id, leave_type_id, year)
    next_balance = Decimal(balance.balance_cache) + amount
    if next_balance < 0 and not allow_overdraft:
        fail(409, "insufficient_leave_balance", "Available leave balance is not sufficient")
    balance.balance_cache = next_balance
    item = LeaveLedgerEntry(organization_id=org_id, employee_id=employee_id, leave_type_id=leave_type_id,
                            request_id=request_id, entry_type=entry_type, amount=amount,
                            balance_after=next_balance, idempotency_key=key, reason=reason, actor_user_id=actor_id)
    db.add(item)
    await db.flush()
    return item


async def leave_days(db: AsyncSession, org_id: uuid.UUID, employee: Employee,
                     policy: LeavePolicy, payload: LeaveRequestCreate) -> Decimal:
    if payload.end_date < payload.start_date:
        fail(422, "invalid_leave_range", "Leave end date cannot precede start date")
    if payload.start_date.year != payload.end_date.year:
        fail(422, "leave_year_boundary", "Submit separate requests for dates in different leave years")
    if payload.start_date < date.today() + timedelta(days=policy.minimum_notice_days):
        fail(422, "leave_notice_required", "The requested dates do not meet this policy's minimum notice")
    if policy.maximum_consecutive_days and (payload.end_date - payload.start_date).days + 1 > policy.maximum_consecutive_days:
        fail(422, "leave_duration_limit", "Request exceeds the policy's maximum consecutive days")
    days = []
    current = payload.start_date
    while current <= payload.end_date:
        if current.weekday() in policy.working_days:
            days.append(current)
        current += timedelta(days=1)
    calendar_ids = list((await db.scalars(select(HolidayCalendar.id).where(
        HolidayCalendar.organization_id == org_id, HolidayCalendar.is_active.is_(True),
        or_(HolidayCalendar.branch_id.is_(None), HolidayCalendar.branch_id == employee.branch_id)))).all())
    if calendar_ids:
        holidays = (await db.scalars(select(Holiday.holiday_date).where(
            Holiday.organization_id == org_id, Holiday.calendar_id.in_(calendar_ids),
            Holiday.is_active.is_(True), Holiday.optional.is_(False),
            or_(Holiday.holiday_date.between(payload.start_date, payload.end_date),
                and_(Holiday.recurrence == "yearly", func.extract("month", Holiday.holiday_date) >= payload.start_date.month,
                     func.extract("month", Holiday.holiday_date) <= payload.end_date.month))))).all()
        holiday_days = {value.replace(year=payload.start_date.year) if value.year != payload.start_date.year else value for value in holidays}
        days = [day for day in days if day not in holiday_days]
    if payload.start_half or payload.end_half:
        if not policy.allow_half_day:
            fail(422, "half_day_not_allowed", "This leave policy does not allow half-day leave")
        if payload.start_date != payload.end_date:
            if payload.start_half and payload.end_half:
                days = [*days[:-1], Decimal("0.5"), Decimal("0.5")]
            elif payload.start_half:
                days = [*days[:-1], Decimal("0.5")]
            elif payload.end_half:
                days = [*days[:-1], Decimal("0.5")]
        else:
            days = [Decimal("0.5")] if days else []
    amount = sum((value if isinstance(value, Decimal) else Decimal("1") for value in days), Decimal("0"))
    if amount <= 0: fail(422, "no_workdays", "Leave range does not contain a working day")
    return amount


@router.get("/leave/types")
async def list_leave_types(membership=Depends(require_permission("leave.view")), db: AsyncSession = Depends(get_db)):
    return (await db.scalars(select(LeaveType).where(LeaveType.organization_id == membership.organization_id)
                             .order_by(LeaveType.name))).all()


@router.post("/leave/types", status_code=201)
async def create_leave_type(payload: LeaveTypeCreate, membership=Depends(require_permission("leave.policy.manage")),
                            db: AsyncSession = Depends(get_db)):
    item = LeaveType(organization_id=membership.organization_id, name=payload.name.strip(),
                     code=payload.code.strip().upper(), paid=payload.paid)
    db.add(item)
    try: await db.commit()
    except IntegrityError:
        await db.rollback(); fail(409, "leave_type_exists", "Leave type code already exists in this organization")
    await db.refresh(item)
    return item


@router.patch("/leave/types/{leave_type_id}")
async def update_leave_type(leave_type_id: uuid.UUID, payload: LeaveTypeCreate,
                            membership=Depends(require_permission("leave.policy.manage")), user: User = Depends(current_user),
                            db: AsyncSession = Depends(get_db)):
    item = await db.scalar(select(LeaveType).where(LeaveType.id == leave_type_id,
                                                    LeaveType.organization_id == membership.organization_id).with_for_update())
    if not item: fail(404, "leave_type_not_found", "Leave type not found")
    item.name = payload.name.strip()
    item.code = payload.code.strip().upper()
    item.paid = payload.paid
    await audit(db, membership.organization_id, user, "leave.type.updated", "leave_type", item.id)
    try: await db.commit()
    except IntegrityError:
        await db.rollback(); fail(409, "leave_type_exists", "Leave type code already exists in this organization")
    await db.refresh(item)
    return item


@router.get("/leave/policies")
async def list_leave_policies(membership=Depends(require_permission("leave.policy.manage")), db: AsyncSession = Depends(get_db)):
    return (await db.scalars(select(LeavePolicy).where(LeavePolicy.organization_id == membership.organization_id)
                             .order_by(LeavePolicy.effective_from.desc()))).all()


@router.post("/leave/policies", status_code=201)
async def create_leave_policy(payload: LeavePolicyCreate,
                              membership=Depends(require_permission("leave.policy.manage")), user: User = Depends(current_user),
                              db: AsyncSession = Depends(get_db)):
    leave_type = await db.scalar(select(LeaveType).where(LeaveType.id == payload.leave_type_id,
                                                          LeaveType.organization_id == membership.organization_id))
    if not leave_type: fail(404, "leave_type_not_found", "Leave type not found in this organization")
    await db.scalar(select(Organization.id).where(Organization.id == membership.organization_id).with_for_update())
    overlap = await db.scalar(select(LeavePolicy.id).where(
        LeavePolicy.organization_id == membership.organization_id, LeavePolicy.leave_type_id == payload.leave_type_id,
        LeavePolicy.is_active.is_(True), LeavePolicy.effective_from <= (payload.effective_until or date.max),
        or_(LeavePolicy.effective_until.is_(None), LeavePolicy.effective_until >= payload.effective_from)))
    if overlap: fail(409, "leave_policy_period_conflict", "Another policy already covers the requested effective period")
    if len(set(payload.working_days)) != len(payload.working_days) or any(day not in range(7) for day in payload.working_days):
        fail(422, "invalid_working_days", "Working days must be unique weekdays from 0 to 6")
    if payload.effective_until and payload.effective_until < payload.effective_from:
        fail(422, "invalid_effective_dates", "Policy end date cannot precede its start date")
    item = LeavePolicy(organization_id=membership.organization_id, **payload.model_dump())
    db.add(item)
    await audit(db, membership.organization_id, user, "leave.policy.created", "leave_policy", item.id)
    await db.commit()
    await db.refresh(item)
    return item


@router.get("/leave/policies/assignments")
async def list_leave_policy_assignments(membership=Depends(require_permission("leave.policy.manage")),
                                        db: AsyncSession = Depends(get_db)):
    return (await db.scalars(select(LeavePolicyAssignment).where(
        LeavePolicyAssignment.organization_id == membership.organization_id)
        .order_by(LeavePolicyAssignment.effective_from.desc()).limit(1000))).all()


@router.patch("/leave/policies/{policy_id}")
async def revise_leave_policy(policy_id: uuid.UUID, payload: LeavePolicyCreate,
                              membership=Depends(require_permission("leave.policy.manage")), user: User = Depends(current_user),
                              db: AsyncSession = Depends(get_db)):
    previous = await db.scalar(select(LeavePolicy).where(LeavePolicy.id == policy_id,
                                                          LeavePolicy.organization_id == membership.organization_id).with_for_update())
    if not previous: fail(404, "leave_policy_not_found", "Leave policy not found")
    if payload.leave_type_id != previous.leave_type_id:
        fail(422, "leave_policy_type_immutable", "Create a separate policy to change the leave type")
    if payload.effective_from <= previous.effective_from:
        fail(422, "leave_policy_history_immutable", "A revised policy must start after the original effective date")
    overlap = await db.scalar(select(LeavePolicy.id).where(
        LeavePolicy.organization_id == membership.organization_id,
        LeavePolicy.leave_type_id == payload.leave_type_id, LeavePolicy.id != previous.id,
        LeavePolicy.effective_from <= (payload.effective_until or date.max),
        or_(LeavePolicy.effective_until.is_(None), LeavePolicy.effective_until >= payload.effective_from),
        LeavePolicy.is_active.is_(True)))
    if overlap: fail(409, "leave_policy_period_conflict", "Another policy already covers the requested effective period")
    previous.effective_until = payload.effective_from - timedelta(days=1)
    previous.is_active = True
    item = LeavePolicy(organization_id=membership.organization_id, **payload.model_dump())
    db.add(item)
    await audit(db, membership.organization_id, user, "leave.policy.revised", "leave_policy", item.id,
                {"previous_policy_id": str(previous.id), "effective_from": payload.effective_from.isoformat()})
    await db.commit()
    await db.refresh(item)
    return item


@router.post("/leave/policies/assignments", status_code=201)
async def assign_leave_policy(payload: LeavePolicyAssignmentCreate,
                              membership=Depends(require_permission("leave.policy.manage")), user: User = Depends(current_user),
                              db: AsyncSession = Depends(get_db)):
    policy = await db.scalar(select(LeavePolicy).where(LeavePolicy.id == payload.policy_id,
                                                        LeavePolicy.organization_id == membership.organization_id))
    if not policy: fail(404, "leave_policy_not_found", "Leave policy not found")
    await db.scalar(select(Organization.id).where(Organization.id == membership.organization_id).with_for_update())
    scope_model = Employee if payload.employee_id else Branch if payload.branch_id else Department
    scope_id = payload.employee_id or payload.branch_id or payload.department_id
    if not await db.scalar(select(scope_model.id).where(scope_model.id == scope_id,
                                                         scope_model.organization_id == membership.organization_id)):
        fail(404, "assignment_scope_not_found", "Leave policy scope not found in this organization")
    scope_column = (LeavePolicyAssignment.employee_id if payload.employee_id else
                    LeavePolicyAssignment.branch_id if payload.branch_id else LeavePolicyAssignment.department_id)
    overlap = await db.scalar(select(LeavePolicyAssignment.id).where(
        LeavePolicyAssignment.organization_id == membership.organization_id,
        LeavePolicyAssignment.policy_id == policy.id, scope_column == scope_id,
        LeavePolicyAssignment.effective_from <= (payload.effective_until or date.max),
        or_(LeavePolicyAssignment.effective_until.is_(None), LeavePolicyAssignment.effective_until >= payload.effective_from)))
    if overlap: fail(409, "leave_policy_assignment_conflict", "An assignment for this scope overlaps the effective dates")
    item = LeavePolicyAssignment(organization_id=membership.organization_id, **payload.model_dump())
    db.add(item)
    await audit(db, membership.organization_id, user, "leave.policy.assigned", "leave_policy_assignment", item.id)
    await db.commit()
    await db.refresh(item)
    return item


@router.get("/leave/me/balances")
async def my_leave_balances(year: int = Query(default_factory=lambda: date.today().year, ge=2000, le=2200),
                            membership=Depends(require_permission("leave.apply")), user: User = Depends(current_user),
                            db: AsyncSession = Depends(get_db)):
    employee = await employee_for_user(db, membership.organization_id, user)
    types = (await db.scalars(select(LeaveType).where(LeaveType.organization_id == membership.organization_id,
                                                       LeaveType.is_active.is_(True)))).all()
    balances = []
    for leave_type in types:
        item = await db.scalar(select(EmployeeLeaveBalance).where(
            EmployeeLeaveBalance.organization_id == membership.organization_id,
            EmployeeLeaveBalance.employee_id == employee.id, EmployeeLeaveBalance.leave_type_id == leave_type.id,
            EmployeeLeaveBalance.leave_year == year))
        try:
            policy = await active_leave_policy(db, membership.organization_id, employee, leave_type.id, date.today())
        except HTTPException as error:
            if error.status_code != 409: raise
            policy = None
        balances.append({"leave_type": leave_type, "policy": policy,
                         "available": item.balance_cache if item else Decimal("0")})
    return balances


@router.get("/leave/employees/{employee_id}/balances")
async def employee_leave_balances(employee_id: uuid.UUID, year: int = Query(ge=2000, le=2200),
                                  membership=Depends(require_permission("leave.manage")),
                                  db: AsyncSession = Depends(get_db)):
    employee = await scoped_employee(db, membership.organization_id, employee_id)
    types = (await db.scalars(select(LeaveType).where(LeaveType.organization_id == membership.organization_id)
                              .order_by(LeaveType.name))).all()
    rows = []
    for leave_type in types:
        balance = await db.scalar(select(EmployeeLeaveBalance).where(
            EmployeeLeaveBalance.organization_id == membership.organization_id,
            EmployeeLeaveBalance.employee_id == employee.id, EmployeeLeaveBalance.leave_type_id == leave_type.id,
            EmployeeLeaveBalance.leave_year == year))
        entries = list((await db.scalars(select(LeaveLedgerEntry).where(
            LeaveLedgerEntry.organization_id == membership.organization_id,
            LeaveLedgerEntry.employee_id == employee.id, LeaveLedgerEntry.leave_type_id == leave_type.id,
            LeaveLedgerEntry.created_at >= datetime(year, 1, 1, tzinfo=timezone.utc),
            LeaveLedgerEntry.created_at < datetime(year + 1, 1, 1, tzinfo=timezone.utc)).order_by(LeaveLedgerEntry.created_at))).all())
        totals = {name: sum((Decimal(entry.amount) for entry in entries if entry.entry_type == name), Decimal("0"))
                  for name in ("opening", "accrual", "consumption", "adjustment", "carry_forward", "expiry", "restoration")}
        rows.append({"leave_type": leave_type, "opening_balance": totals["opening"], "accrued": totals["accrual"],
                     "used": -totals["consumption"], "adjustments": totals["adjustment"] + totals["restoration"],
                     "carry_forward": totals["carry_forward"], "expired": -totals["expiry"],
                     "available": balance.balance_cache if balance else Decimal("0"), "ledger": entries})
    return {"employee_id": employee.id, "employee_name": f"{employee.first_name} {employee.last_name}", "year": year, "balances": rows}


@router.post("/leave/balances/adjust", status_code=201)
async def adjust_leave_balance(payload: LeaveBalanceAdjustment,
                               membership=Depends(require_permission("leave.balance.adjust")), user: User = Depends(current_user),
                               db: AsyncSession = Depends(get_db)):
    employee = await scoped_employee(db, membership.organization_id, payload.employee_id)
    leave_type = await db.scalar(select(LeaveType).where(LeaveType.id == payload.leave_type_id,
                                                          LeaveType.organization_id == membership.organization_id))
    if not leave_type: fail(404, "leave_type_not_found", "Leave type not found")
    employee = await db.scalar(select(Employee).where(Employee.id == employee.id).with_for_update())
    try:
        policy = await active_leave_policy(db, membership.organization_id, employee, leave_type.id,
                                           date(payload.leave_year, 12, 31))
    except HTTPException as error:
        if error.status_code != 409: raise
        policy = None
    item = await ledger_change(db, membership.organization_id, employee.id, leave_type.id, payload.leave_year,
                               payload.amount, "adjustment", f"adjustment:{uuid.uuid4()}", payload.reason, user.id,
                               allow_overdraft=bool(policy and policy.allow_overdraft))
    await audit(db, membership.organization_id, user, "leave.balance.adjusted", "leave_ledger_entry", item.id,
                {"employee_id": str(employee.id), "leave_type_id": str(leave_type.id), "amount": str(payload.amount)})
    await db.commit()
    await db.refresh(item)
    return item


@router.post("/leave/accruals/run")
async def run_leave_accrual(year: int, month: int | None = None,
                            membership=Depends(require_permission("leave.balance.adjust")), user: User = Depends(current_user),
                            db: AsyncSession = Depends(get_db)):
    if year < 2000 or year > 2200 or (month is not None and month not in range(1, 13)):
        fail(422, "invalid_accrual_period", "Specify a valid year and optional month")
    created = await accrue_leave_period(db, membership.organization_id, year, month)
    await audit(db, membership.organization_id, user, "leave.accrual.completed", "leave_accrual",
                uuid.uuid4(), {"year": year, "month": month, "entries": created})
    await db.commit()
    return {"created_entries": created, "year": year, "month": month}


@router.post("/leave/carry-forward/run")
async def run_leave_carry_forward(year: int,
                                  membership=Depends(require_permission("leave.balance.adjust")), user: User = Depends(current_user),
                                  db: AsyncSession = Depends(get_db)):
    if year < 2001 or year > 2200:
        fail(422, "invalid_carry_period", "Specify a valid carry-forward year")
    created = await carry_forward_leave_year(db, membership.organization_id, year)
    await audit(db, membership.organization_id, user, "leave.carry_forward.completed", "leave_carry_forward",
                uuid.uuid4(), {"year": year, "entries": created})
    await db.commit()
    return {"created_entries": created, "year": year}


@router.post("/leave/requests", status_code=201)
async def apply_leave(payload: LeaveRequestCreate, membership=Depends(require_permission("leave.apply")),
                      user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    employee = await employee_for_user(db, membership.organization_id, user)
    employee = await db.scalar(select(Employee).where(Employee.id == employee.id).with_for_update())
    leave_type = await db.scalar(select(LeaveType).where(LeaveType.id == payload.leave_type_id,
                                                          LeaveType.organization_id == membership.organization_id,
                                                          LeaveType.is_active.is_(True)))
    if not leave_type: fail(404, "leave_type_not_found", "Active leave type not found")
    policy = await active_leave_policy(db, membership.organization_id, employee, leave_type.id, payload.start_date)
    if not policy.probation_eligible and employee.employment_status == "probation":
        fail(409, "leave_not_eligible", "This policy does not allow leave during probation")
    if payload.start_half and payload.start_date != payload.end_date and not policy.allow_half_day:
        fail(422, "half_day_not_allowed", "This leave policy does not allow half-day leave")
    amount = await leave_days(db, membership.organization_id, employee, policy, payload)
    existing = await db.scalar(select(LeaveRequest.id).where(
        LeaveRequest.organization_id == membership.organization_id, LeaveRequest.employee_id == employee.id,
        LeaveRequest.status.in_(["pending", "approved"]), LeaveRequest.start_date <= payload.end_date,
        LeaveRequest.end_date >= payload.start_date))
    if existing: fail(409, "leave_overlap", "Leave request overlaps an existing pending or approved request")
    balance = await balance_row(db, membership.organization_id, employee.id, leave_type.id, payload.start_date.year)
    pending = await db.scalar(select(func.coalesce(func.sum(LeaveRequest.requested_days), 0)).where(
        LeaveRequest.organization_id == membership.organization_id, LeaveRequest.employee_id == employee.id,
        LeaveRequest.leave_type_id == leave_type.id, LeaveRequest.status == "pending",
        func.extract("year", LeaveRequest.start_date) == payload.start_date.year)) or Decimal(0)
    if not policy.allow_overdraft and Decimal(balance.balance_cache) - Decimal(pending) < amount:
        fail(409, "insufficient_leave_balance", "Available leave balance is not sufficient for this request")
    item = LeaveRequest(organization_id=membership.organization_id, employee_id=employee.id,
                        leave_type_id=leave_type.id, policy_id=policy.id, start_date=payload.start_date,
                        end_date=payload.end_date, start_half=payload.start_half, end_half=payload.end_half,
                        requested_days=amount, reason=payload.reason)
    db.add(item)
    await db.flush()
    level = 1
    if policy.approval_mode in {"manager", "manager_then_hr"} and employee.reporting_manager_id:
        manager = await db.scalar(select(Employee).where(Employee.id == employee.reporting_manager_id,
                                                          Employee.organization_id == membership.organization_id))
        if manager and manager.user_id:
            db.add(LeaveApproval(organization_id=membership.organization_id, request_id=item.id,
                                 approval_level=level, approver_user_id=manager.user_id))
            level += 1
    if policy.approval_mode in {"hr", "manager_then_hr"} or level == 1:
        db.add(LeaveApproval(organization_id=membership.organization_id, request_id=item.id,
                             approval_level=level, approver_user_id=None))
    await audit(db, membership.organization_id, user, "leave.request.submitted", "leave_request", item.id,
                {"requested_days": str(amount)})
    await db.commit()
    await db.refresh(item)
    return item


@router.get("/leave/requests")
async def list_leave_requests(status: str | None = None, start_date: date | None = None, end_date: date | None = None,
                              membership=Depends(require_permission("leave.view")), user: User = Depends(current_user),
                              db: AsyncSession = Depends(get_db)):
    query = select(LeaveRequest).where(LeaveRequest.organization_id == membership.organization_id)
    if not await db.scalar(select(Membership.id).where(Membership.id == membership.id)):
        fail(403, "membership_required", "Active membership is required")
    if status: query = query.where(LeaveRequest.status == status)
    if start_date: query = query.where(LeaveRequest.end_date >= start_date)
    if end_date: query = query.where(LeaveRequest.start_date <= end_date)
    can_manage = any([await has_permission(db, membership.id, "leave.manage"),
                      await has_permission(db, membership.id, "leave.approve")])
    if not can_manage:
        employee = await db.scalar(select(Employee).where(Employee.organization_id == membership.organization_id,
                                                           Employee.user_id == user.id))
        if employee: query = query.where(LeaveRequest.employee_id == employee.id)
        else: query = query.where(LeaveRequest.id.is_(None))
    return (await db.scalars(query.order_by(LeaveRequest.created_at.desc()).limit(300))).all()


@router.get("/leave/approvals")
async def leave_approval_inbox(membership=Depends(require_permission("leave.approve")), user: User = Depends(current_user),
                               db: AsyncSession = Depends(get_db)):
    query = select(LeaveApproval, LeaveRequest).join(LeaveRequest, and_(LeaveRequest.id == LeaveApproval.request_id,
                                                                         LeaveRequest.organization_id == LeaveApproval.organization_id)).where(
        LeaveApproval.organization_id == membership.organization_id, LeaveApproval.status == "pending",
        LeaveRequest.status == "pending")
    rows = (await db.execute(query.order_by(LeaveApproval.approval_level, LeaveApproval.created_at))).all()
    output = []
    for approval, request in rows:
        previous_pending = await db.scalar(select(LeaveApproval.id).where(
            LeaveApproval.organization_id == membership.organization_id, LeaveApproval.request_id == request.id,
            LeaveApproval.approval_level < approval.approval_level, LeaveApproval.status == "pending"))
        if previous_pending: continue
        if approval.approver_user_id in {None, user.id}:
            employee = await db.scalar(select(Employee).where(Employee.id == request.employee_id,
                                                               Employee.organization_id == membership.organization_id))
            leave_type = await db.scalar(select(LeaveType).where(LeaveType.id == request.leave_type_id,
                                                                  LeaveType.organization_id == membership.organization_id))
            output.append({"approval": approval, "request": request,
                           "employee_name": f"{employee.first_name} {employee.last_name}" if employee else "Employee",
                           "leave_type": leave_type.name if leave_type else "Leave"})
    return output


@router.post("/leave/requests/{request_id}/decision")
async def decide_leave_request(request_id: uuid.UUID, payload: DecisionInput,
                               membership=Depends(require_permission("leave.approve")), user: User = Depends(current_user),
                               db: AsyncSession = Depends(get_db)):
    item = await db.scalar(select(LeaveRequest).where(LeaveRequest.id == request_id,
                                                       LeaveRequest.organization_id == membership.organization_id).with_for_update())
    if not item: fail(404, "leave_request_not_found", "Leave request not found")
    if item.status != "pending": fail(409, "leave_already_decided", "Leave request is no longer pending")
    approval = await db.scalar(select(LeaveApproval).where(LeaveApproval.request_id == item.id,
                                                           LeaveApproval.organization_id == membership.organization_id,
                                                           LeaveApproval.status == "pending")
                               .order_by(LeaveApproval.approval_level).with_for_update())
    if not approval: fail(409, "approval_missing", "Leave approval workflow has no pending approval step")
    if approval.approver_user_id and approval.approver_user_id != user.id:
        fail(403, "not_assigned_approver", "This approval step is assigned to another user")
    approval.status = "approved" if payload.action == "approve" else "rejected"
    approval.comments = payload.reason
    approval.decided_at = datetime.now(timezone.utc)
    if payload.action == "reject":
        item.status = "rejected"
    else:
        next_step = await db.scalar(select(LeaveApproval.id).where(LeaveApproval.request_id == item.id,
                                                                    LeaveApproval.organization_id == membership.organization_id,
                                                                    LeaveApproval.status == "pending", LeaveApproval.approval_level > approval.approval_level))
        if not next_step:
            employee = await scoped_employee(db, membership.organization_id, item.employee_id)
            employee = await db.scalar(select(Employee).where(Employee.id == employee.id).with_for_update())
            item.status = "approved"
            policy = await db.scalar(select(LeavePolicy).where(LeavePolicy.id == item.policy_id,
                                                                LeavePolicy.organization_id == membership.organization_id)) if item.policy_id else None
            await ledger_change(db, membership.organization_id, employee.id, item.leave_type_id, item.start_date.year,
                                -Decimal(item.requested_days), "consumption", f"leave-use:{item.id}",
                                f"Approved leave request {item.id}", user.id, item.id,
                                allow_overdraft=bool(policy and policy.allow_overdraft))
    await audit(db, membership.organization_id, user, f"leave.request.{payload.action}", "leave_request", item.id,
                {"reason": payload.reason})
    await db.commit()
    await db.refresh(item)
    return item


@router.post("/leave/requests/{request_id}/cancel")
async def cancel_leave_request(request_id: uuid.UUID, membership=Depends(require_permission("leave.cancel")),
                               user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    employee = await employee_for_user(db, membership.organization_id, user)
    item = await db.scalar(select(LeaveRequest).where(LeaveRequest.id == request_id,
                                                       LeaveRequest.organization_id == membership.organization_id,
                                                       LeaveRequest.employee_id == employee.id).with_for_update())
    if not item: fail(404, "leave_request_not_found", "Leave request not found")
    if item.status not in {"pending", "approved"}: fail(409, "leave_not_cancellable", "This leave request cannot be cancelled")
    if item.start_date <= date.today(): fail(409, "leave_already_started", "Leave cannot be cancelled on or after its start date")
    if item.status == "approved":
        employee = await db.scalar(select(Employee).where(Employee.id == employee.id).with_for_update())
        await ledger_change(db, membership.organization_id, employee.id, item.leave_type_id, item.start_date.year,
                            Decimal(item.requested_days), "restoration", f"leave-restore:{item.id}",
                            f"Cancelled approved leave request {item.id}", user.id, item.id)
    item.status = "cancelled"
    await audit(db, membership.organization_id, user, "leave.request.cancelled", "leave_request", item.id)
    await db.commit()
    return {"id": item.id, "status": item.status}


@router.get("/leave/ledger")
async def leave_ledger(employee_id: uuid.UUID | None = None, leave_type_id: uuid.UUID | None = None,
                       membership=Depends(require_permission("leave.view")), user: User = Depends(current_user),
                       db: AsyncSession = Depends(get_db)):
    query = select(LeaveLedgerEntry).where(LeaveLedgerEntry.organization_id == membership.organization_id)
    if employee_id:
        employee = await scoped_employee(db, membership.organization_id, employee_id)
        if employee.user_id != user.id and not await has_permission(db, membership.id, "leave.manage"):
            fail(403, "permission_denied", "You cannot view this employee's leave ledger")
        query = query.where(LeaveLedgerEntry.employee_id == employee_id)
    else:
        own = await db.scalar(select(Employee.id).where(Employee.organization_id == membership.organization_id,
                                                        Employee.user_id == user.id))
        can_manage = await has_permission(db, membership.id, "leave.manage")
        if own and not can_manage: query = query.where(LeaveLedgerEntry.employee_id == own)
    if leave_type_id: query = query.where(LeaveLedgerEntry.leave_type_id == leave_type_id)
    return (await db.scalars(query.order_by(LeaveLedgerEntry.created_at.desc()).limit(500))).all()


@router.get("/leave/calendar")
async def leave_calendar(start_date: date, end_date: date,
                         membership=Depends(require_permission("leave.view")), db: AsyncSession = Depends(get_db)):
    if end_date < start_date or (end_date - start_date).days > 93: fail(422, "invalid_date_range", "Leave calendar range cannot exceed 93 days")
    rows = (await db.execute(select(LeaveRequest, Employee.first_name, Employee.last_name).join(
        Employee, and_(Employee.id == LeaveRequest.employee_id, Employee.organization_id == LeaveRequest.organization_id)).where(
        LeaveRequest.organization_id == membership.organization_id, Employee.organization_id == membership.organization_id,
        LeaveRequest.status == "approved", LeaveRequest.start_date <= end_date, LeaveRequest.end_date >= start_date))).all()
    return [{"request": request, "employee_name": f"{first} {last}"} for request, first, last in rows]


@router.get("/leave/reports/balances")
async def leave_balance_report(year: int = Query(ge=2000, le=2200),
                               membership=Depends(require_permission("leave.manage")), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(EmployeeLeaveBalance, Employee.first_name, Employee.last_name, LeaveType.name)
                             .join(Employee, and_(Employee.id == EmployeeLeaveBalance.employee_id,
                                                  Employee.organization_id == EmployeeLeaveBalance.organization_id))
                             .join(LeaveType, and_(LeaveType.id == EmployeeLeaveBalance.leave_type_id,
                                                   LeaveType.organization_id == EmployeeLeaveBalance.organization_id))
                             .where(EmployeeLeaveBalance.organization_id == membership.organization_id,
                                    EmployeeLeaveBalance.leave_year == year))).all()
    return [{"employee_id": balance.employee_id, "employee_name": f"{first} {last}", "leave_type": name,
             "year": year, "balance": balance.balance_cache} for balance, first, last, name in rows]


@router.post("/overtime/policies", status_code=201)
async def create_overtime_policy(payload: OvertimePolicyCreate,
                                 membership=Depends(require_permission("overtime.manage")), db: AsyncSession = Depends(get_db)):
    if payload.maximum_minutes_per_day < payload.minimum_minutes:
        fail(422, "invalid_overtime_limits", "Maximum daily overtime must be at least the minimum")
    if payload.effective_until and payload.effective_until < payload.effective_from:
        fail(422, "invalid_effective_dates", "Policy end date cannot precede its start date")
    item = OvertimePolicy(organization_id=membership.organization_id, **payload.model_dump())
    db.add(item)
    await db.commit()
    await db.refresh(item)
    return item


@router.get("/overtime/policies")
async def list_overtime_policies(membership=Depends(require_permission("overtime.manage")), db: AsyncSession = Depends(get_db)):
    return (await db.scalars(select(OvertimePolicy).where(OvertimePolicy.organization_id == membership.organization_id)
                             .order_by(OvertimePolicy.effective_from.desc()))).all()


@router.post("/overtime/requests", status_code=201)
async def request_overtime(payload: OvertimeRequestCreate,
                           membership=Depends(require_permission("overtime.apply")), user: User = Depends(current_user),
                           db: AsyncSession = Depends(get_db)):
    employee = await employee_for_user(db, membership.organization_id, user)
    employee = await db.scalar(select(Employee).where(Employee.id == employee.id).with_for_update())
    policy = await db.scalar(select(OvertimePolicy).where(
        OvertimePolicy.organization_id == membership.organization_id, OvertimePolicy.is_active.is_(True),
        OvertimePolicy.effective_from <= payload.work_date,
        or_(OvertimePolicy.effective_until.is_(None), OvertimePolicy.effective_until >= payload.work_date))
        .order_by(OvertimePolicy.effective_from.desc()))
    if not policy: fail(409, "overtime_policy_missing", "Configure an active overtime policy before submitting a request")
    minutes = int((payload.end_at.astimezone(timezone.utc) - payload.start_at.astimezone(timezone.utc)).total_seconds() // 60)
    if minutes < policy.minimum_minutes or minutes > policy.maximum_minutes_per_day:
        fail(422, "overtime_duration_invalid", "Overtime duration is outside the active policy limits")
    item = OvertimeRecord(organization_id=membership.organization_id, employee_id=employee.id, policy_id=policy.id,
                          work_date=payload.work_date, start_at=payload.start_at.astimezone(timezone.utc),
                          end_at=payload.end_at.astimezone(timezone.utc), duration_minutes=minutes,
                          reason=payload.reason)
    db.add(item)
    await db.flush()
    level = 1
    if policy.approval_mode in {"manager", "manager_then_hr"} and employee.reporting_manager_id:
        manager = await db.scalar(select(Employee).where(Employee.id == employee.reporting_manager_id,
                                                          Employee.organization_id == membership.organization_id))
        if manager and manager.user_id:
            db.add(OvertimeApproval(organization_id=membership.organization_id, overtime_id=item.id,
                                    approval_level=level, approver_user_id=manager.user_id))
            level += 1
    if policy.approval_mode in {"hr", "manager_then_hr"} or level == 1:
        db.add(OvertimeApproval(organization_id=membership.organization_id, overtime_id=item.id,
                                approval_level=level, approver_user_id=None))
    await audit(db, membership.organization_id, user, "overtime.requested", "overtime_record", item.id,
                {"duration_minutes": minutes})
    await db.commit()
    await db.refresh(item)
    return item


@router.get("/overtime/records")
async def list_overtime_records(status: str | None = None, start_date: date | None = None, end_date: date | None = None,
                                membership=Depends(require_permission("overtime.view")), db: AsyncSession = Depends(get_db)):
    query = select(OvertimeRecord).where(OvertimeRecord.organization_id == membership.organization_id)
    if status: query = query.where(OvertimeRecord.status == status)
    if start_date: query = query.where(OvertimeRecord.work_date >= start_date)
    if end_date: query = query.where(OvertimeRecord.work_date <= end_date)
    return (await db.scalars(query.order_by(OvertimeRecord.work_date.desc()).limit(300))).all()


@router.get("/overtime/approvals")
async def overtime_approvals(membership=Depends(require_permission("overtime.approve")), user: User = Depends(current_user),
                             db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(OvertimeApproval, OvertimeRecord).join(
        OvertimeRecord, and_(OvertimeRecord.id == OvertimeApproval.overtime_id,
                             OvertimeRecord.organization_id == OvertimeApproval.organization_id)).where(
        OvertimeApproval.organization_id == membership.organization_id, OvertimeApproval.status == "pending",
        OvertimeRecord.status == "pending").order_by(OvertimeApproval.approval_level))).all()
    output = []
    for approval, record in rows:
        previous = await db.scalar(select(OvertimeApproval.id).where(
            OvertimeApproval.organization_id == membership.organization_id, OvertimeApproval.overtime_id == record.id,
            OvertimeApproval.approval_level < approval.approval_level, OvertimeApproval.status == "pending"))
        if not previous and approval.approver_user_id in {None, user.id}: output.append({"approval": approval, "record": record})
    return output


@router.post("/overtime/records/{record_id}/decision")
async def decide_overtime(record_id: uuid.UUID, payload: DecisionInput,
                          membership=Depends(require_permission("overtime.approve")), user: User = Depends(current_user),
                          db: AsyncSession = Depends(get_db)):
    record = await db.scalar(select(OvertimeRecord).where(OvertimeRecord.id == record_id,
                                                           OvertimeRecord.organization_id == membership.organization_id).with_for_update())
    if not record: fail(404, "overtime_not_found", "Overtime request not found")
    if record.status != "pending": fail(409, "overtime_already_decided", "Overtime request is no longer pending")
    approval = await db.scalar(select(OvertimeApproval).where(
        OvertimeApproval.organization_id == membership.organization_id, OvertimeApproval.overtime_id == record.id,
        OvertimeApproval.status == "pending").order_by(OvertimeApproval.approval_level).with_for_update())
    if not approval: fail(409, "approval_missing", "Overtime approval workflow has no pending step")
    if approval.approver_user_id and approval.approver_user_id != user.id: fail(403, "not_assigned_approver", "This step is assigned to another approver")
    approval.status = "approved" if payload.action == "approve" else "rejected"
    approval.comments = payload.reason
    approval.decided_at = datetime.now(timezone.utc)
    next_step = await db.scalar(select(OvertimeApproval.id).where(
        OvertimeApproval.organization_id == membership.organization_id, OvertimeApproval.overtime_id == record.id,
        OvertimeApproval.status == "pending", OvertimeApproval.approval_level > approval.approval_level))
    if payload.action == "reject": record.status = "rejected"
    elif not next_step: record.status = "approved"
    await audit(db, membership.organization_id, user, f"overtime.{payload.action}", "overtime_record", record.id,
                {"reason": payload.reason})
    await db.commit()
    await db.refresh(record)
    return record
