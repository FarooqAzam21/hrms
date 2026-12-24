"""Add tenant-scoped payroll and statutory configuration."""
from alembic import op
import sqlalchemy as sa

from app.models import Base

revision = "0005_payroll"
down_revision = "0004_workforce"
branch_labels = None
depends_on = None

TABLES = [
    "payroll_companies", "payroll_calendars", "payroll_periods", "pay_components",
    "pay_structures", "pay_structure_lines", "salary_assignments", "salary_assignment_lines",
    "payroll_tax_configurations", "payroll_tax_slabs", "payroll_tax_adjustments", "payroll_statutory_rules",
    "payroll_minimum_wage_rules", "payroll_loans", "payroll_runs", "payroll_loan_ledger",
    "payroll_reimbursements", "payroll_variables", "payroll_items", "payroll_approvals", "payroll_corrections",
]
PERMISSIONS = {
    "payroll.read": "View payroll runs and reports",
    "payroll.manage": "Configure payroll calendars and calculate payroll",
    "payroll.salary.manage": "Manage salary structures and employee salary assignments",
    "payroll.tax.manage": "Configure payroll tax rules",
    "payroll.statutory.manage": "Configure statutory contributions and minimum wages",
    "payroll.approve": "Approve payroll runs",
    "payroll.finalize": "Finalize approved payroll runs",
    "payroll.correct": "Create audited payroll correction and reversal records",
    "payroll.loan.manage": "Manage employee loans and advances",
    "payroll.reimbursement.manage": "Review and approve reimbursements",
    "payroll.reimbursement.submit": "Submit employee expense reimbursements",
    "payroll.payslip.self": "View personal payslips",
}


def upgrade():
    bind = op.get_bind()
    # Keep this revision's schema stable as the ORM gains later columns.
    migration_metadata = sa.MetaData()
    later_columns = {
        "payroll_runs": {"compliance_overrides"},
        "payroll_statutory_rules": {"jurisdiction", "calculation_basis"},
    }
    # Clone all metadata so string-based foreign keys can resolve to existing
    # foundation tables such as organizations, users, roles, and employees.
    for name, source in Base.metadata.tables.items():
        table = source.to_metadata(migration_metadata)
        for column_name in later_columns.get(name, set()):
            if column_name in table.c:
                table._columns.remove(table.c[column_name])
    migration_tables = [migration_metadata.tables[name] for name in TABLES]
    migration_metadata.create_all(bind=bind, tables=migration_tables, checkfirst=True)
    permissions = Base.metadata.tables["permissions"]
    roles = Base.metadata.tables["roles"]
    role_permissions = Base.metadata.tables["role_permissions"]
    for key, description in PERMISSIONS.items():
        row = bind.execute(sa.select(permissions.c.id).where(permissions.c.key == key)).first()
        permission_id = row[0] if row else __import__("uuid").uuid4()
        if not row:
            bind.execute(permissions.insert().values(id=permission_id, key=key, description=description))
        system_roles = bind.execute(sa.select(roles.c.id).where(roles.c.is_system.is_(True))).scalars().all()
        for role_id in system_roles:
            exists = bind.execute(sa.select(role_permissions.c.id).where(
                role_permissions.c.role_id == role_id,
                role_permissions.c.permission_id == permission_id,
            )).first()
            if not exists:
                bind.execute(role_permissions.insert().values(id=__import__("uuid").uuid4(), role_id=role_id, permission_id=permission_id))


def downgrade():
    bind = op.get_bind()
    permissions = Base.metadata.tables["permissions"]
    role_permissions = Base.metadata.tables["role_permissions"]
    for key in PERMISSIONS:
        row = bind.execute(sa.select(permissions.c.id).where(permissions.c.key == key)).first()
        if row:
            bind.execute(role_permissions.delete().where(role_permissions.c.permission_id == row[0]))
            bind.execute(permissions.delete().where(permissions.c.id == row[0]))
    for name in reversed(TABLES):
        Base.metadata.tables[name].drop(bind=bind, checkfirst=True)
