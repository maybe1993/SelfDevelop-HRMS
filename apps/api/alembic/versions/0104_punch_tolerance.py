"""登记员工打卡宽限，并区分异常分钟数与实际分钟数。"""
from alembic import op
import sqlalchemy as sa


revision = '0104_punch_tolerance'
down_revision = '0103_punch_time_basis'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'attendance_punch_tolerance',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('name', sa.String(64), nullable=False),
        sa.Column('start_date', sa.Date, nullable=False),
        sa.Column('end_date', sa.Date, nullable=False),
        sa.Column('late_tolerance', sa.Integer, nullable=False),
        sa.Column('early_tolerance', sa.Integer, nullable=False),
        sa.Column('status', sa.String(8), server_default='draft', nullable=False),
        sa.Column('created_by', sa.Integer, sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('activated_by', sa.Integer, sa.ForeignKey('app_user.id', ondelete='RESTRICT')),
        sa.Column('activated_at', sa.DateTime(timezone=True)),
        sa.Column('activation_reason', sa.String(300)),
        sa.Column('deactivated_by', sa.Integer, sa.ForeignKey('app_user.id', ondelete='RESTRICT')),
        sa.Column('deactivated_at', sa.DateTime(timezone=True)),
        sa.Column('deactivation_reason', sa.String(300)),
        sa.CheckConstraint("length(trim(name)) > 0", name='name_not_blank'),
        sa.CheckConstraint("end_date - start_date BETWEEN 0 AND 365", name='date_range'),
        sa.CheckConstraint("late_tolerance BETWEEN 0 AND 1440", name='late_tolerance_range'),
        sa.CheckConstraint("early_tolerance BETWEEN 0 AND 1440", name='early_tolerance_range'),
        sa.CheckConstraint("status IN ('draft', 'active', 'inactive')", name='valid_status'),
    )
    op.create_table(
        'attendance_punch_tolerance_employee',
        sa.Column('rule_id', sa.Integer, sa.ForeignKey('attendance_punch_tolerance.id', ondelete='RESTRICT'),
                  primary_key=True),
        sa.Column('employee_id', sa.Integer, sa.ForeignKey('employee.id', ondelete='RESTRICT'), primary_key=True),
    )
    op.create_index('ix_attendance_punch_tolerance_employee_employee_id',
                    'attendance_punch_tolerance_employee', ['employee_id'])
    op.add_column('daily_attendance', sa.Column('actual_late_minutes', sa.Integer))
    op.add_column('daily_attendance', sa.Column('actual_early_leave_minutes', sa.Integer))


def downgrade():
    if op.get_bind().scalar(sa.text(
        'SELECT EXISTS (SELECT 1 FROM attendance_punch_tolerance) OR EXISTS ('
        'SELECT 1 FROM daily_attendance WHERE actual_late_minutes IS NOT NULL OR actual_early_leave_minutes IS NOT NULL)'
    )):
        raise RuntimeError('已有员工宽限规则或实际迟到早退记录，请使用升级前的备份恢复。')
    op.drop_column('daily_attendance', 'actual_early_leave_minutes')
    op.drop_column('daily_attendance', 'actual_late_minutes')
    op.drop_table('attendance_punch_tolerance_employee')
    op.drop_table('attendance_punch_tolerance')
