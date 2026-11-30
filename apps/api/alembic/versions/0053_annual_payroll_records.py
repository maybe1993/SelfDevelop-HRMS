"""年度款采用和扣款结转记录；旧工资依据保持空值。"""
from alembic import op
import sqlalchemy as sa

revision = '0053_annual_payroll_records'
down_revision = '0052_annual_payment_plans'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('payroll_detail', sa.Column('annual_payroll_basis', sa.JSON(none_as_null=True), nullable=True))
    op.create_table('payroll_annual_record',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('employee_id', sa.Integer(), sa.ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('period', sa.String(7), nullable=False),
        sa.Column('detail_id', sa.Integer(), sa.ForeignKey('payroll_detail.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('concentrated_amount', sa.Numeric(18,2), nullable=False),
        sa.Column('incurred_deductions', sa.Numeric(18,2), nullable=False),
        sa.Column('applied_deductions', sa.Numeric(18,2), nullable=False),
        sa.Column('carry_balance', sa.Numeric(18,2), nullable=False),
        sa.Column('basis', sa.JSON(), nullable=False),
        sa.Column('digest', sa.String(64), nullable=False),
        sa.Column('created_by', sa.Integer(), sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint('employee_id','period',name='uq_annual_record_employee_period'),
        sa.UniqueConstraint('detail_id',name='uq_annual_record_detail'),
        sa.CheckConstraint('concentrated_amount >= 0 AND incurred_deductions >= 0 AND applied_deductions >= 0 AND carry_balance >= 0',name='ck_annual_record_nonnegative'))


def downgrade():
    raise RuntimeError('年度款与待扣款记录须保留，请先核对兼容恢复方案')
