"""Add tenant-scoped attendance, shift, leave and overtime management."""
import uuid
from datetime import datetime, timezone

from alembic import op
from sqlalchemy import insert, select

from app.models import Base

revision = "0003_workforce"
down_revision = "0002_employee"
branch_labels = None
depends_on = None

PERMISSIONS = {
    "attendance.view": "View attendance records and reports",
    "attendance.check_in": "Record personal attendance check-in",
    "attendance.check_out": "Record personal attendance check-out",
    "attendance.manage": "Manage attendance records",
    "attendance.correct": "Request or manage attendance corrections",
    "attendance.approve": "Approve attendance corrections",
    "attendance.policy.manage": "Manage attendance policies",
    "shifts.view": "View shifts and assignments",
    "shifts.create": "Create shifts",
    "shifts.update": "Update shifts",
    "shifts.assign": "Assign shifts",
    "leave.view": "View leave and leave balances",
    "leave.apply": "Apply for leave",
    "leave.cancel": "Cancel leave requests",
    "leave.approve": "Approve leave requests",
    "leave.manage": "Manage leave types and requests",
    "leave.balance.adjust": "Adjust employee leave balances",
    "leave.policy.manage": "Manage leave policies",
    "overtime.view": "View overtime records",
    "overtime.apply": "Apply for overtime",
    "overtime.approve": "Approve overtime requests",
    "overtime.manage": "Manage overtime records and policies",
}

WORKFORCE_TABLES = (
    "overtime_approvals", "overtime_records", "overtime_policies", "leave_ledger_entries", "leave_approvals",
    "leave_requests", "employee_leave_balances", "leave_policy_assignments", "leave_policies", "leave_types",
    "attendance_correction_approvals", "attendance_events", "attendance_correction_requests",
    "attendance_records", "shift_schedules", "shift_assignments", "shifts", "weekly_off_policies",
    "holidays", "holiday_calendars", "attendance_devices", "attendance_sources", "attendance_policies",
)


def upgrade():
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind, checkfirst=True)
    permissions = Base.metadata.tables["permissions"]
    role_permissions = Base.metadata.tables["role_permissions"]
    roles = Base.metadata.tables["roles"]
    existing = dict(bind.execute(select(permissions.c.key, permissions.c.id)
                                 .where(permissions.c.key.in_(PERMISSIONS))).all())
    now = datetime.now(timezone.utc)
    for key, description in PERMISSIONS.items():
        if key not in existing:
            permission_id = uuid.uuid4()
            bind.execute(insert(permissions).values(id=permission_id, key=key, description=description,
                                                    created_at=now, updated_at=now))
            existing[key] = permission_id
    owner_role_ids = bind.execute(select(roles.c.id).where(roles.c.is_system.is_(True))).scalars().all()
    for role_id in owner_role_ids:
        for permission_id in existing.values():
            assigned = bind.execute(select(role_permissions.c.id).where(
                role_permissions.c.role_id == role_id, role_permissions.c.permission_id == permission_id
            )).scalar_one_or_none()
            if assigned is None:
                bind.execute(insert(role_permissions).values(id=uuid.uuid4(), role_id=role_id,
                                                              permission_id=permission_id))


def downgrade():
    bind = op.get_bind()
    permissions = Base.metadata.tables["permissions"]
    role_permissions = Base.metadata.tables["role_permissions"]
    permission_ids = select(permissions.c.id).where(permissions.c.key.in_(PERMISSIONS))
    # Remove grants and definitions introduced by this revision. Existing Phase 0/1 schema is retained.
    from sqlalchemy import delete
    bind.execute(delete(role_permissions).where(role_permissions.c.permission_id.in_(permission_ids)))
    bind.execute(delete(permissions).where(permissions.c.key.in_(PERMISSIONS)))
    for name in WORKFORCE_TABLES:
        Base.metadata.tables[name].drop(bind=bind, checkfirst=True)
