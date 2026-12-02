"""班次的打卡要求，以及日报按排班或实际打卡计算的说明。"""
from alembic import op
import sqlalchemy as sa

revision = '0075_shift_punch_requirement'
down_revision = '0074_payroll_attendance_period'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('attendance_shift', sa.Column('punch_required', sa.Boolean(), nullable=False, server_default=sa.true()))
    op.add_column('daily_attendance', sa.Column('normal_time_basis', sa.JSON(), nullable=True))


def downgrade():
    op.drop_column('daily_attendance', 'normal_time_basis')
    op.drop_column('attendance_shift', 'punch_required')
