"""Add tenant-scoped employee management records and permissions."""
import uuid
from datetime import datetime, timezone

from alembic import op
from sqlalchemy import delete, insert, select

from app.models import Base

revision = "0002_employee"
down_revision = "0001_phase0"
branch_labels = None
depends_on = None

PERMISSIONS = {
    "employees.view": "View employee profiles and directory",
    "employees.create": "Create employee records",
    "employees.update": "Update employee records and history",
    "employees.archive": "Archive employee records",
    "employees.documents.view": "View employee documents",
    "employees.documents.upload": "Upload employee documents",
    "employees.documents.delete": "Delete employee documents",
    "employees.history.view": "View employee history",
    "employees.import": "Import employees",
    "employees.export": "Export employee records",
}


def upgrade():
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind, checkfirst=True)
    permissions = Base.metadata.tables["permissions"]
    role_permissions = Base.metadata.tables["role_permissions"]
    roles = Base.metadata.tables["roles"]
    existing = dict(bind.execute(select(permissions.c.key, permissions.c.id).where(permissions.c.key.in_(PERMISSIONS))).all())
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
            assigned = bind.execute(select(role_permissions.c.id).where(role_permissions.c.role_id == role_id,
                                                                         role_permissions.c.permission_id == permission_id)).scalar_one_or_none()
            if assigned is None:
                bind.execute(insert(role_permissions).values(id=uuid.uuid4(), role_id=role_id,
                                                              permission_id=permission_id))


def downgrade():
    bind = op.get_bind()
    permissions = Base.metadata.tables["permissions"]
    role_permissions = Base.metadata.tables["role_permissions"]
    keys = list(PERMISSIONS)
    permission_ids = select(permissions.c.id).where(permissions.c.key.in_(keys))
    bind.execute(delete(role_permissions).where(role_permissions.c.permission_id.in_(permission_ids)))
    bind.execute(delete(permissions).where(permissions.c.key.in_(keys)))
    for table in ("employee_import_jobs", "employee_documents", "employee_employment_history",
                  "employee_emergency_contacts", "employee_addresses", "employee_custom_fields", "employees"):
        Base.metadata.tables[table].drop(bind=bind, checkfirst=True)
