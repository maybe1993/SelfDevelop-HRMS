"""在原锁定历史和日报保留缺卡核定依据；不补写旧资料。"""
from alembic import op
import sqlalchemy as sa

revision = '0049_lock_closing_basis'
down_revision = '0048_public_attendance'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('attendance_lock_event', sa.Column('closing_basis', sa.JSON(none_as_null=True), nullable=True))
    for name in ('closing_result', 'closing_basis'):
        op.add_column('daily_attendance', sa.Column(name, sa.JSON(none_as_null=True), nullable=True))
    op.add_column('payroll_detail', sa.Column('absence_payroll_basis', sa.JSON(none_as_null=True), nullable=True))


def downgrade():
    # 核定和解锁历史都要保留，不能因程序回退删除。
    raise RuntimeError('考勤核定依据和锁定历史需要保留，请先核对兼容回退方案')
