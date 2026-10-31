"""日报输入核对及月报引用；不为历史结果补有效标记。"""
from alembic import op
import sqlalchemy as sa
revision='0023_attendance_inputs'
down_revision='0022_attendance_basis'
branch_labels=None
depends_on=None


def upgrade():
    op.add_column('daily_attendance',sa.Column('input_signature',sa.String(64),nullable=True))
    op.add_column('attendance_month_summary',sa.Column('input_snapshot',sa.JSON(),nullable=True))


def downgrade():
    op.drop_column('attendance_month_summary','input_snapshot')
    op.drop_column('daily_attendance','input_signature')
