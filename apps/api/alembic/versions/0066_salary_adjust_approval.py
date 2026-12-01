"""记录调薪申请实际采用的档案及原年度发放安排。"""
from alembic import op
import sqlalchemy as sa

revision = '0066_salary_adjust_approval'
down_revision = '0065_contract_manual_change'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('salary_adjust_approval_effect',
        sa.Column('instance_id', sa.Integer(), sa.ForeignKey('flow_instance.id', ondelete='RESTRICT'), primary_key=True),
        sa.Column('employee_id', sa.Integer(), sa.ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('approved_by', sa.Integer(), sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('source_profile_id', sa.Integer(), sa.ForeignKey('salary_profile.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('profile_id', sa.Integer(), sa.ForeignKey('salary_profile.id', ondelete='RESTRICT'), unique=True, nullable=False),
        sa.Column('source_signature', sa.String(64), nullable=False),
        sa.Column('effective_date', sa.Date(), nullable=False),
        sa.Column('salary_kind', sa.String(16), nullable=False),
        sa.Column('new_amount', sa.Numeric(14,2), nullable=False),
        sa.Column('annual_plan_versions', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("salary_kind IN ('monthly','annual')", name='salary_kind'),
        sa.CheckConstraint('new_amount >= 0', name='nonnegative_amount'))


def downgrade():
    raise RuntimeError('调薪办理记录和历史薪资须保留，请使用已核对的备份恢复。')
