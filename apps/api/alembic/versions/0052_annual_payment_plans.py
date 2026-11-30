"""新增逐人年度发放计划，不补写旧工资或自动生成计划。"""
from alembic import op
import sqlalchemy as sa

revision = '0052_annual_payment_plans'
down_revision = '0051_role_field_visibility'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('payroll_annual_plan',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('employee_id', sa.Integer(), sa.ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('year', sa.Integer(), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('month_ratios', sa.JSON(), nullable=False),
        sa.Column('salary_profiles', sa.JSON(), nullable=False),
        sa.Column('reason', sa.Text(), nullable=False),
        sa.Column('created_by', sa.Integer(), sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('digest', sa.String(64), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint('employee_id', 'year', 'version', name='uq_annual_employee_year_version'),
        sa.CheckConstraint('year BETWEEN 1900 AND 9998', name='ck_annual_plan_year'),
        sa.CheckConstraint('version > 0', name='ck_annual_plan_version'))


def downgrade():
    raise RuntimeError('年度计划须保留，请先核对兼容恢复方案')
