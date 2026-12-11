"""保存病假工资的员工核定和地区规则版本。"""
from alembic import op
import sqlalchemy as sa


revision = '0107_sick_leave_pay'
down_revision = '0106_payroll_month_start'
branch_labels = None
depends_on = None


def _timestamps():
    return [sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())
            for name in ('created_at', 'updated_at')]


def upgrade():
    op.create_table(
        'sick_leave_pay_assessment',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('employee_id', sa.Integer, sa.ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('effective_from', sa.Date, nullable=False),
        sa.Column('version', sa.Integer, nullable=False),
        sa.Column('service_months', sa.Integer, nullable=False),
        sa.Column('monthly_base', sa.Numeric(14, 2), nullable=False),
        sa.Column('source', sa.String(500), nullable=False),
        sa.Column('reason', sa.String(500), nullable=False),
        sa.Column('created_by', sa.Integer, nullable=False),
        *_timestamps(),
        sa.UniqueConstraint('employee_id', 'effective_from', 'version'),
        sa.CheckConstraint('version > 0', name='version'),
        sa.CheckConstraint('service_months >= 0 AND monthly_base >= 0', name='values'),
    )
    op.create_table(
        'sick_leave_pay_rule',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('policy_code', sa.String(32), nullable=False),
        sa.Column('effective_from', sa.Date, nullable=False),
        sa.Column('version', sa.Integer, nullable=False),
        sa.Column('duration_mode', sa.String(16), nullable=False),
        sa.Column('reason', sa.String(500), nullable=False),
        sa.Column('created_by', sa.Integer, nullable=False),
        *_timestamps(),
        sa.UniqueConstraint('policy_code', 'effective_from', 'version'),
        sa.CheckConstraint('version > 0', name='version'),
        sa.CheckConstraint("duration_mode IN ('continuous', 'calendar_year', 'none')", name='duration_mode'),
    )
    op.create_table(
        'sick_leave_pay_band',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('rule_id', sa.Integer, sa.ForeignKey('sick_leave_pay_rule.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('service_from_months', sa.Integer, nullable=False),
        sa.Column('service_to_months', sa.Integer),
        sa.Column('duration_from_days', sa.Numeric(12, 6), nullable=False),
        sa.Column('duration_to_days', sa.Numeric(12, 6)),
        sa.Column('pay_ratio', sa.Numeric(12, 6), nullable=False),
        sa.UniqueConstraint('rule_id', 'service_from_months', 'duration_from_days'),
        sa.CheckConstraint('service_from_months >= 0 AND (service_to_months IS NULL OR '
                           'service_to_months > service_from_months)', name='service_range'),
        sa.CheckConstraint('duration_from_days >= 0 AND (duration_to_days IS NULL OR '
                           'duration_to_days > duration_from_days)', name='duration_range'),
        sa.CheckConstraint('pay_ratio >= 0', name='pay_ratio'),
    )


def downgrade():
    if op.get_bind().scalar(sa.text(
        'SELECT EXISTS (SELECT 1 FROM sick_leave_pay_assessment) '
        'OR EXISTS (SELECT 1 FROM sick_leave_pay_rule)'
    )):
        raise RuntimeError('已有病假工资核定或地区规则，请使用升级前的备份恢复。')
    op.drop_table('sick_leave_pay_band')
    op.drop_table('sick_leave_pay_rule')
    op.drop_table('sick_leave_pay_assessment')
