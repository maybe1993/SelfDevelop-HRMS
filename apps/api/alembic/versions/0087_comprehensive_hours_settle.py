"""综合工时确认、结转、调休及工资采用的来源。"""
from alembic import op
import sqlalchemy as sa

revision = '0087_comprehensive_hours_settle'
down_revision = '0086_training_exam_policy'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('comprehensive_hours_settlement',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('rule_id', sa.Integer, sa.ForeignKey('comprehensive_hours_rule.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('employee_id', sa.Integer, sa.ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('start_date', sa.Date, nullable=False),
        sa.Column('end_date', sa.Date, nullable=False),
        sa.Column('action', sa.String(12), nullable=False),
        sa.Column('reason', sa.String(300), nullable=False),
        sa.Column('source_digest', sa.String(64), nullable=False),
        sa.Column('sources', sa.JSON, nullable=False),
        sa.Column('carry_source_id', sa.Integer, sa.ForeignKey('comprehensive_hours_settlement.id', ondelete='RESTRICT'), unique=True),
        sa.Column('carry_in_minutes', sa.Integer, nullable=False),
        sa.Column('carry_out_minutes', sa.Integer, nullable=False),
        sa.Column('settlement_balance_minutes', sa.Integer, nullable=False),
        sa.Column('salary_minutes', sa.Integer, nullable=False),
        sa.Column('salary_month', sa.String(7)),
        sa.Column('salary_detail_id', sa.Integer, sa.ForeignKey('payroll_detail.id', ondelete='RESTRICT')),
        sa.Column('comp_type', sa.String(24)),
        sa.Column('comp_quota_id', sa.Integer, sa.ForeignKey('leave_quota.id', ondelete='RESTRICT')),
        sa.Column('comp_credit_minutes', sa.Integer, nullable=False),
        sa.Column('comp_debit_minutes', sa.Numeric(16, 2), nullable=False),
        sa.Column('comp_expires_on', sa.Date),
        sa.Column('comp_allocations', sa.JSON(none_as_null=True)),
        sa.Column('actor_id', sa.Integer, sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('confirmed_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint('employee_id', 'start_date', 'end_date', name='uq_comprehensive_hours_employee_period'),
        sa.CheckConstraint("end_date >= start_date AND action IN ('carry','settle')", name='comprehensive_hours_period_action'),
        sa.CheckConstraint('salary_minutes >= 0 AND comp_credit_minutes >= 0 AND comp_debit_minutes >= 0',
                           name='comprehensive_hours_nonnegative_usage'),
        sa.CheckConstraint('(salary_minutes = 0 AND salary_month IS NULL) OR (salary_minutes > 0 AND salary_month IS NOT NULL)',
                           name='comprehensive_hours_salary_target'),
    )
    op.create_index('ix_comprehensive_hours_salary_month_employee', 'comprehensive_hours_settlement', ['salary_month', 'employee_id'])
    op.create_index('ix_comprehensive_hours_comp_quota', 'comprehensive_hours_settlement', ['comp_quota_id'])
    op.add_column('payroll_detail', sa.Column('comprehensive_hours_basis', sa.JSON(none_as_null=True)))


def downgrade():
    row = op.get_bind().execute(sa.text('SELECT 1 FROM comprehensive_hours_settlement LIMIT 1')).first()
    if row is not None:
        raise RuntimeError('已有综合工时确认记录，需保留结转、调休和工资来源，不能直接回退。')
    op.drop_column('payroll_detail', 'comprehensive_hours_basis')
    op.drop_table('comprehensive_hours_settlement')
