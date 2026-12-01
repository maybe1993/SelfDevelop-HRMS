"""仅新增参保经办记录，已有参保区间和工资不补写。"""
from alembic import op
import sqlalchemy as sa

revision = '0069_insurance_monthly_changes'
down_revision = '0068_salary_contract_basis'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('insurance_monthly_change',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('employee_id', sa.Integer(), sa.ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('effective_month', sa.String(7), nullable=False), sa.Column('request_id', sa.String(36), nullable=False),
        sa.Column('reason', sa.String(500), nullable=False),
        sa.Column('actor_id', sa.Integer(), sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint('employee_id','request_id', name='uq_ins_month_emp_request'))
    op.create_index('ix_ins_month_emp_period','insurance_monthly_change',['employee_id','effective_month','id'])
    op.create_table('insurance_monthly_component',
        sa.Column('change_id', sa.Integer(), sa.ForeignKey('insurance_monthly_change.id', ondelete='RESTRICT'), primary_key=True),
        sa.Column('component', sa.String(2), primary_key=True), sa.Column('status', sa.String(8), nullable=False),
        sa.Column('policy_id', sa.Integer(), sa.ForeignKey('si_policy.id', ondelete='RESTRICT')),
        sa.Column('declared_base', sa.Numeric(14,2)),
        sa.CheckConstraint("component IN ('si','hf')", name='component_kind'),
        sa.CheckConstraint("(status='active' AND policy_id IS NOT NULL AND declared_base>0 AND declared_base IS NOT NULL) "
                           "OR (status='stopped' AND policy_id IS NULL AND declared_base IS NULL)", name='component_terms'))


def downgrade():
    raise RuntimeError('参保办理记录须保留，请使用已核对的备份恢复。')
