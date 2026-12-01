"""转正、调动审批的到期安排；保留原员工及历史流水。"""
from alembic import op
import sqlalchemy as sa

revision = '0062_personnel_approval_effects'
down_revision = '0061_legacy_payroll_doc_links'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('personnel_approval_effect',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('instance_id', sa.Integer(), sa.ForeignKey('flow_instance.id', ondelete='RESTRICT'), nullable=False, unique=True),
        sa.Column('employee_id', sa.Integer(), sa.ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('business_type', sa.String(24), nullable=False),
        sa.Column('effective_date', sa.Date(), nullable=False),
        sa.Column('source_hash', sa.String(64), nullable=False),
        sa.Column('source_snapshot', sa.JSON(), nullable=False),
        sa.Column('target_department_id', sa.Integer(), nullable=True),
        sa.Column('target_position_id', sa.Integer(), nullable=True),
        sa.Column('status', sa.String(24), nullable=False),
        sa.Column('message', sa.Text(), nullable=False),
        sa.Column('applied_event_id', sa.Integer(), sa.ForeignKey('lifecycle_event.id', ondelete='RESTRICT'), nullable=True),
        sa.Column('applied_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('cancelled_by', sa.Integer(), sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=True),
        sa.Column('cancellation_reason', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("business_type IN ('regular','transfer')", name='ck_personnel_approval_effect_personnel_effect_kind'),
        sa.CheckConstraint("status IN ('pending','applied','needs_review','cancelled')", name='ck_personnel_approval_effect_personnel_effect_status'))
    op.create_index('ix_personnel_approval_effect_employee_id', 'personnel_approval_effect', ['employee_id'])
    op.create_index('ix_personnel_approval_effect_effective_date', 'personnel_approval_effect', ['effective_date'])


def downgrade():
    raise RuntimeError('人事审批安排及原生效记录须保留，请使用已核对的备份恢复方案。')
