"""Initial multi-tenant identity and organization schema."""
from alembic import op
from app.models import Base
revision = "0001_phase0"
down_revision = None
branch_labels = None
depends_on = None
PHASE0_TABLES = [Base.metadata.tables[name] for name in (
    "organizations", "organization_settings", "users", "branches", "departments", "designations",
    "organization_memberships", "roles", "permissions", "role_permissions", "user_roles",
    "refresh_tokens", "audit_logs",
)]

def upgrade(): Base.metadata.create_all(bind=op.get_bind(), tables=PHASE0_TABLES)
def downgrade(): Base.metadata.drop_all(bind=op.get_bind(), tables=PHASE0_TABLES)
