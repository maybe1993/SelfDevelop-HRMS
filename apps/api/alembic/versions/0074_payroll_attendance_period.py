"""逐人为工资月份指定考勤日期。历史工资空值继续代表原自然月。"""
from alembic import op
import sqlalchemy as sa

revision = '0074_payroll_attendance_period'
down_revision = '0073_leave_proof_original'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('payroll_detail', sa.Column('attendance_period_basis', sa.JSON(), nullable=True))
    op.create_table('payroll_attendance_period',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('employee_id', sa.Integer(), sa.ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('pay_month', sa.String(7), nullable=False),
        sa.Column('period_id', sa.Integer(), nullable=False),
        sa.Column('period_name', sa.String(64), nullable=False),
        sa.Column('start_date', sa.Date(), nullable=False),
        sa.Column('end_date', sa.Date(), nullable=False),
        sa.Column('actor_id', sa.Integer(), sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('active', sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint('start_date <= end_date', name='payroll_period_dates'))
    op.create_index('uq_payroll_period_current', 'payroll_attendance_period', ['employee_id','pay_month'],
                    unique=True, postgresql_where=sa.text('active'))


def downgrade():
    raise RuntimeError('工资已采用的考勤周期需要保留，请用已核对的备份恢复。')
