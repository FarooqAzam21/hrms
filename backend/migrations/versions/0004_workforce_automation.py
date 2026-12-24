"""Add safe leave overdraft policy and scheduled task execution records."""
from alembic import op
import sqlalchemy as sa

from app.models import Base

revision = "0004_workforce"
down_revision = "0003_workforce"
branch_labels = None
depends_on = None


def upgrade():
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("leave_policies")}
    if "allow_overdraft" not in columns:
        op.add_column("leave_policies", sa.Column("allow_overdraft", sa.Boolean(), nullable=False,
                                                      server_default=sa.false()))
    Base.metadata.tables["workforce_task_runs"].create(bind=op.get_bind(), checkfirst=True)


def downgrade():
    Base.metadata.tables["workforce_task_runs"].drop(bind=op.get_bind(), checkfirst=True)
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("leave_policies")}
    if "allow_overdraft" in columns:
        with op.batch_alter_table("leave_policies") as batch:
            batch.drop_column("allow_overdraft")
