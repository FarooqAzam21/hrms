"""Add payroll compliance snapshot and jurisdiction metadata."""
from alembic import op
import sqlalchemy as sa


revision = "0006_payroll_integrity"
down_revision = "0005_payroll"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    columns = {table: {column["name"] for column in sa.inspect(bind).get_columns(table)}
               for table in ("payroll_runs", "payroll_statutory_rules")}
    if "compliance_overrides" not in columns["payroll_runs"]:
        op.add_column("payroll_runs", sa.Column(
            "compliance_overrides", sa.JSON(), nullable=False, server_default=sa.text("'[]'")
        ))
    if "jurisdiction" not in columns["payroll_statutory_rules"]:
        op.add_column("payroll_statutory_rules", sa.Column(
            "jurisdiction", sa.String(length=40), nullable=False, server_default="federal"
        ))
    if "calculation_basis" not in columns["payroll_statutory_rules"]:
        op.add_column("payroll_statutory_rules", sa.Column(
            "calculation_basis", sa.String(length=40), nullable=False, server_default="statutory_wage"
        ))


def downgrade():
    bind = op.get_bind()
    columns = {table: {column["name"] for column in sa.inspect(bind).get_columns(table)}
               for table in ("payroll_runs", "payroll_statutory_rules")}
    for table, column in (("payroll_statutory_rules", "calculation_basis"),
                          ("payroll_statutory_rules", "jurisdiction"),
                          ("payroll_runs", "compliance_overrides")):
        if column in columns[table]:
            op.drop_column(table, column)
