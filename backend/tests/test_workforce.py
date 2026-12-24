from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
import uuid

from app.models import AttendanceEvent
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool


def register(client, email="workforce@example.com", name="Workforce Org"):
    result = client.post("/api/v1/auth/register", json={
        "email": email, "full_name": "Workforce Owner", "password": "workforce-owner-password-123",
        "organization_name": name,
    })
    assert result.status_code == 201
    return result.json()


def owner_headers(client, session):
    auth = {"Authorization": f"Bearer {session['access_token']}"}
    organization = client.get("/api/v1/organizations", headers=auth).json()[0]
    return {**auth, "X-Organization-ID": organization["id"]}, organization


def make_employee(client, session):
    headers, org = owner_headers(client, session)
    result = client.post("/api/v1/employees", headers=headers, json={
        "first_name": "Morgan", "last_name": "Taylor", "joining_date": "2024-05-01",
        "user_id": session["user"]["id"],
    })
    assert result.status_code == 201, result.text
    return headers, org, result.json()


def add_attendance_policy(client, headers, **overrides):
    payload = {
        "name": "Standard UTC policy", "timezone_name": "UTC", "start_time": "00:00:00",
        "end_time": "23:59:00", "working_days": [0, 1, 2, 3, 4, 5, 6],
        "grace_minutes": 0, "late_threshold_minutes": 720, "early_threshold_minutes": 720,
        "minimum_minutes": 0, "half_day_minutes": 0, "full_day_minutes": 1,
        "break_minutes": 0, "effective_from": str(date.today() - timedelta(days=1)),
    }
    payload.update(overrides)
    response = client.post("/api/v1/attendance/policies", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_attendance_transitions_multiple_events_and_timezone_policy(client):
    session = register(client)
    headers, _, employee = make_employee(client, session)
    add_attendance_policy(client, headers)
    first = client.post("/api/v1/attendance/me/check-in", headers=headers)
    assert first.status_code == 200, first.text
    duplicate = client.post("/api/v1/attendance/me/check-in", headers=headers)
    assert duplicate.status_code == 409
    started_break = client.post("/api/v1/attendance/me/break-start", headers=headers)
    assert started_break.status_code == 200
    invalid_checkout = client.post("/api/v1/attendance/me/check-out", headers=headers)
    assert invalid_checkout.status_code == 409
    ended_break = client.post("/api/v1/attendance/me/break-end", headers=headers)
    assert ended_break.status_code == 200
    checkout = client.post("/api/v1/attendance/me/check-out", headers=headers)
    assert checkout.status_code == 200
    assert checkout.json()["timezone_name"] == "UTC"
    assert checkout.json()["employee_id"] == employee["id"]
    assert client.post("/api/v1/attendance/me/check-out", headers=headers).status_code == 409
    daily = client.get(f"/api/v1/attendance/daily-summary?work_date={checkout.json()['work_date']}", headers=headers)
    assert daily.status_code == 200
    assert daily.json()["items"][0]["employee_id"] == employee["id"]
    assert daily.json()["items"][0]["status"] == checkout.json()["status"]


def test_attendance_correction_preserves_original_events_and_tenant_scope(client):
    session = register(client)
    headers, org, employee = make_employee(client, session)
    add_attendance_policy(client, headers)
    now = datetime.now(timezone.utc)
    request = client.post("/api/v1/attendance/corrections", headers=headers, json={
        "correction_type": "missing_record", "work_date": date.today().isoformat(),
        "proposed_check_in": (now - timedelta(hours=8)).isoformat(),
        "proposed_check_out": (now - timedelta(minutes=5)).isoformat(), "reason": "Forgot badge at the door",
    })
    assert request.status_code == 201, request.text
    decided = client.post(f"/api/v1/attendance/corrections/{request.json()['id']}/decision", headers=headers,
                          json={"action": "approve", "reason": "Verified with team lead"})
    assert decided.status_code == 200
    assert decided.json()["status"] == "approved"
    engine = create_async_engine(client.app.state.test_database_url, connect_args=getattr(client.app.state, "test_database_connect_args", {}), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def count_events():
        async with factory() as db:
            events = await db.scalars(select(AttendanceEvent).where(
                AttendanceEvent.organization_id == uuid.UUID(org["id"]),
                AttendanceEvent.employee_id == uuid.UUID(employee["id"])))
            return len(events.all())

    import asyncio
    assert asyncio.run(count_events()) == 2
    asyncio.run(engine.dispose())
    outsider = register(client, "attendance-outsider@example.com", "Attendance Outsider")
    outsider_headers, _ = owner_headers(client, outsider)
    forbidden = client.get("/api/v1/attendance/records", headers=outsider_headers,
                           params={"employee_id": employee["id"]})
    assert forbidden.status_code == 200 and forbidden.json()["total"] == 0


def test_shift_assignment_conflicts_overnight_schedule_and_holiday_summary(client):
    session = register(client)
    headers, _, employee = make_employee(client, session)
    shift = client.post("/api/v1/shifts", headers=headers, json={
        "name": "Night shift", "code": "NIGHT", "start_time": "22:00:00", "end_time": "06:00:00",
        "overnight": True, "timezone_name": "Asia/Karachi", "weekdays": [0, 1, 2, 3, 4], "break_minutes": 30,
    })
    assert shift.status_code == 201, shift.text
    assignment_payload = {"shift_id": shift.json()["id"], "employee_id": employee["id"],
                          "effective_from": str(date.today() - timedelta(days=1))}
    assignment = client.post("/api/v1/shifts/assignments", headers=headers, json=assignment_payload)
    assert assignment.status_code == 201, assignment.text
    conflict = client.post("/api/v1/shifts/assignments", headers=headers, json=assignment_payload)
    assert conflict.status_code == 409
    schedule = client.post(f"/api/v1/shifts/assignments/{assignment.json()['id']}/schedule", headers=headers,
                           params={"effective_date": str(date.today()), "shift_id": shift.json()["id"]})
    assert schedule.status_code == 200
    calendar = client.post("/api/v1/holidays/calendars", headers=headers, json={"name": "Company holidays", "timezone_name": "UTC"})
    holiday = client.post(f"/api/v1/holidays/calendars/{calendar.json()['id']}/holidays", headers=headers,
                          json={"name": "Founding day", "holiday_date": str(date.today()), "recurrence": "yearly"})
    assert holiday.status_code == 201
    add_attendance_policy(client, headers)
    summary = client.get("/api/v1/attendance/daily-summary", headers=headers, params={"work_date": str(date.today())})
    assert summary.status_code == 200
    assert summary.json()["items"][0]["status"] == "holiday"


def configure_leave(client, headers):
    leave_type = client.post("/api/v1/leave/types", headers=headers,
                             json={"name": "Annual leave", "code": "ANNUAL", "paid": True})
    assert leave_type.status_code == 201, leave_type.text
    policy = client.post("/api/v1/leave/policies", headers=headers, json={
        "leave_type_id": leave_type.json()["id"], "name": "Annual standard", "annual_entitlement": "24.00",
        "accrual_frequency": "monthly", "allow_half_day": True, "approval_mode": "hr",
        "working_days": [0, 1, 2, 3, 4, 5, 6], "effective_from": str(date.today() - timedelta(days=1)),
    })
    assert policy.status_code == 201, policy.text
    return leave_type.json(), policy.json()


def test_leave_ledger_accrual_idempotency_approval_and_cancellation_restoration(client):
    session = register(client)
    headers, _, employee = make_employee(client, session)
    leave_type, policy = configure_leave(client, headers)
    adjusted = client.post("/api/v1/leave/balances/adjust", headers=headers, json={
        "employee_id": employee["id"], "leave_type_id": leave_type["id"], "leave_year": date.today().year,
        "amount": "5.00", "reason": "Opening balance for test",
    })
    assert adjusted.status_code == 201, adjusted.text
    accrual = client.post("/api/v1/leave/accruals/run", headers=headers,
                          params={"year": date.today().year, "month": date.today().month})
    assert accrual.status_code == 200 and accrual.json()["created_entries"] == 1
    repeated = client.post("/api/v1/leave/accruals/run", headers=headers,
                           params={"year": date.today().year, "month": date.today().month})
    assert repeated.status_code == 200 and repeated.json()["created_entries"] == 0
    start = date.today() + timedelta(days=3)
    request = client.post("/api/v1/leave/requests", headers=headers, json={
        "leave_type_id": leave_type["id"], "start_date": str(start), "end_date": str(start + timedelta(days=1)),
        "reason": "Family plans and personal time",
    })
    assert request.status_code == 201, request.text
    approval = client.post(f"/api/v1/leave/requests/{request.json()['id']}/decision", headers=headers,
                           json={"action": "approve", "reason": "Approved"})
    assert approval.status_code == 200 and approval.json()["status"] == "approved"
    balance = client.get("/api/v1/leave/me/balances", headers=headers, params={"year": date.today().year})
    available = Decimal(str(balance.json()[0]["available"]))
    assert available == Decimal("5.00")
    cancel = client.post(f"/api/v1/leave/requests/{request.json()['id']}/cancel", headers=headers)
    assert cancel.status_code == 200 and cancel.json()["status"] == "cancelled"
    after = client.get("/api/v1/leave/me/balances", headers=headers, params={"year": date.today().year}).json()
    assert Decimal(str(after[0]["available"])) == Decimal("5.00") + Decimal("2.00")
    ledger = client.get("/api/v1/leave/ledger", headers=headers, params={"employee_id": employee["id"]})
    assert ledger.status_code == 200
    assert [entry["entry_type"] for entry in ledger.json()].count("consumption") == 1
    assert [entry["entry_type"] for entry in ledger.json()].count("restoration") == 1


def test_leave_policy_and_balance_tenant_validation_and_approval_permissions(client):
    first = register(client)
    headers, _, employee = make_employee(client, first)
    leave_type, _ = configure_leave(client, headers)
    outsider = register(client, "leave-outsider@example.com", "Leave Outsider")
    outsider_headers, _ = owner_headers(client, outsider)
    unauthorized = client.post("/api/v1/leave/balances/adjust", headers=outsider_headers, json={
        "employee_id": employee["id"], "leave_type_id": leave_type["id"], "leave_year": date.today().year,
        "amount": "2", "reason": "Cross tenant attempt",
    })
    assert unauthorized.status_code == 404
    foreign_policy = client.post("/api/v1/leave/policies", headers=outsider_headers, json={
        "leave_type_id": leave_type["id"], "name": "Foreign", "annual_entitlement": "10",
        "effective_from": str(date.today()),
    })
    assert foreign_policy.status_code == 404


def test_overtime_duration_and_approval_workflow(client):
    session = register(client)
    headers, _, _ = make_employee(client, session)
    policy = client.post("/api/v1/overtime/policies", headers=headers, json={
        "name": "Standard overtime", "minimum_minutes": 30, "maximum_minutes_per_day": 240,
        "approval_mode": "hr", "effective_from": str(date.today() - timedelta(days=1)),
    })
    assert policy.status_code == 201, policy.text
    start = datetime.now(timezone.utc) - timedelta(hours=3)
    request = client.post("/api/v1/overtime/requests", headers=headers, json={
        "work_date": str(date.today()), "start_at": start.isoformat(),
        "end_at": (start + timedelta(minutes=90)).isoformat(), "reason": "Production release support",
    })
    assert request.status_code == 201, request.text
    assert request.json()["duration_minutes"] == 90
    decision = client.post(f"/api/v1/overtime/records/{request.json()['id']}/decision", headers=headers,
                           json={"action": "approve", "reason": "Approved for release"})
    assert decision.status_code == 200 and decision.json()["status"] == "approved"


def test_shift_assignment_update_rejects_overlaps_and_preserves_history(client):
    session = register(client)
    headers, _, employee = make_employee(client, session)
    shift = client.post("/api/v1/shifts", headers=headers, json={
        "name": "Day", "code": "DAY", "start_time": "09:00", "end_time": "17:00",
        "timezone_name": "UTC", "weekdays": [0, 1, 2, 3, 4], "break_minutes": 30,
    }).json()
    tomorrow = date.today() + timedelta(days=1)
    assignment = client.post("/api/v1/shifts/assignments", headers=headers, json={
        "shift_id": shift["id"], "employee_id": employee["id"], "effective_from": str(date.today()),
        "effective_until": str(tomorrow),
    })
    assert assignment.status_code == 201, assignment.text
    conflict = client.post("/api/v1/shifts/assignments", headers=headers, json={
        "shift_id": shift["id"], "employee_id": employee["id"], "effective_from": str(tomorrow),
    })
    assert conflict.status_code == 409
    updated = client.patch(f"/api/v1/shifts/assignments/{assignment.json()['id']}", headers=headers, json={
        "shift_id": shift["id"], "employee_id": employee["id"], "effective_from": str(date.today()),
        "effective_until": str(date.today()),
    })
    assert updated.status_code == 200, updated.text
    history = client.get("/api/v1/shifts/assignments", headers=headers).json()
    assert len(history) == 1 and history[0]["effective_until"] == str(date.today())


def test_leave_policy_revision_assignment_and_overdraft_policy(client):
    session = register(client)
    headers, _, employee = make_employee(client, session)
    leave_type, policy = configure_leave(client, headers)
    tomorrow = date.today() + timedelta(days=1)
    revised = client.patch(f"/api/v1/leave/policies/{policy['id']}", headers=headers, json={
        "leave_type_id": leave_type["id"], "name": "Annual revised", "annual_entitlement": "30",
        "accrual_frequency": "monthly", "maximum_balance": "40", "carry_forward_limit": "5",
        "expiry_months": 12, "minimum_notice_days": 0, "allow_half_day": True,
        "probation_eligible": True, "allow_overdraft": True, "approval_mode": "hr",
        "working_days": [0, 1, 2, 3, 4, 5, 6], "effective_from": str(tomorrow),
        "effective_until": None,
    })
    assert revised.status_code == 200, revised.text
    listed = client.get("/api/v1/leave/policies", headers=headers).json()
    prior = next(row for row in listed if row["id"] == policy["id"])
    assert prior["effective_until"] == str(date.today())
    assignment = client.post("/api/v1/leave/policies/assignments", headers=headers, json={
        "policy_id": revised.json()["id"], "employee_id": employee["id"], "effective_from": str(tomorrow),
    })
    assert assignment.status_code == 201, assignment.text
    conflict = client.post("/api/v1/leave/policies/assignments", headers=headers, json={
        "policy_id": revised.json()["id"], "employee_id": employee["id"], "effective_from": str(tomorrow),
    })
    assert conflict.status_code == 409
    opening = client.post("/api/v1/leave/balances/adjust", headers=headers, json={
        "employee_id": employee["id"], "leave_type_id": leave_type["id"], "leave_year": date.today().year,
        "amount": "1", "reason": "Opening available balance",
    })
    assert opening.status_code == 201


def test_scheduled_carry_forward_and_expiry_are_idempotent(client):
    import asyncio
    from app.models import EmployeeLeaveBalance
    from app.tasks.workforce import _expire_leave

    headers, org, employee = make_employee(client, register(client, "expire@example.com", "Expiry org"))
    leave_type, policy = configure_leave(client, headers)
    revised_payload = {
        "leave_type_id": leave_type["id"], "name": "Expiring annual", "annual_entitlement": "12",
        "accrual_frequency": "monthly", "carry_forward_limit": "4", "expiry_months": 1,
        "effective_from": str(date.today() - timedelta(days=1)), "working_days": [0, 1, 2, 3, 4, 5, 6],
    }
    # The existing policy itself is revised with expiry; its historical identifier stays intact.
    changed = client.patch(f"/api/v1/leave/policies/{policy['id']}", headers=headers, json={
        **revised_payload, "effective_from": str(date.today() + timedelta(days=1)),
    })
    assert changed.status_code == 200, changed.text
    adjusted = client.post("/api/v1/leave/balances/adjust", headers=headers, json={
        "employee_id": employee["id"], "leave_type_id": leave_type["id"], "leave_year": date.today().year,
        "amount": "1", "reason": "Opening carry-forward balance",
    })
    assert adjusted.status_code == 201
    accrual = client.post("/api/v1/leave/accruals/run", headers=headers,
                          params={"year": date.today().year, "month": date.today().month})
    assert accrual.status_code == 200 and accrual.json()["created_entries"] == 1
    carry = client.post("/api/v1/leave/carry-forward/run", headers=headers, params={"year": date.today().year + 1})
    again = client.post("/api/v1/leave/carry-forward/run", headers=headers, params={"year": date.today().year + 1})
    assert carry.status_code == 200 and carry.json()["created_entries"] == 1
    assert again.status_code == 200 and again.json()["created_entries"] == 0

    engine = create_async_engine(client.app.state.test_database_url, connect_args=getattr(client.app.state, "test_database_connect_args", {}), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def expire_future_credits():
        async with factory() as db:
            count = await _expire_leave(db, uuid.UUID(org["id"]),
                                        datetime.now(timezone.utc) + timedelta(days=75))
            await db.commit()
            return count

    assert asyncio.run(expire_future_credits()) >= 1
    assert asyncio.run(expire_future_credits()) == 0
    asyncio.run(engine.dispose())


def test_missing_checkout_reconciliation_keeps_events_immutable(client):
    import asyncio
    from app.models import AttendanceEvent
    from app.tasks.workforce import _reconcile_attendance

    session = register(client)
    headers, org, employee = make_employee(client, session)
    add_attendance_policy(client, headers)
    checkin = client.post("/api/v1/attendance/me/check-in", headers=headers)
    assert checkin.status_code == 200
    engine = create_async_engine(client.app.state.test_database_url, connect_args=getattr(client.app.state, "test_database_connect_args", {}), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def reconcile():
        async with factory() as db:
            return await _reconcile_attendance(db, uuid.UUID(org["id"]), datetime.now(timezone.utc) + timedelta(days=2))

    assert asyncio.run(reconcile()) == 1
    async def count_events():
        async with factory() as db:
            events = await db.scalars(select(AttendanceEvent).where(
                AttendanceEvent.organization_id == uuid.UUID(org["id"]),
                AttendanceEvent.employee_id == uuid.UUID(employee["id"])))
            return len(events.all())

    assert asyncio.run(count_events()) == 1
    asyncio.run(engine.dispose())
