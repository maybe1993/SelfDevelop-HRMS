"""保留合同审批真正办理的结果及原条款。"""
from alembic import op
import sqlalchemy as sa

revision = '0064_contract_approval_effect'
down_revision = '0063_last_pay_date'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('contract_approval_effect',
        sa.Column('instance_id', sa.Integer(), sa.ForeignKey('flow_instance.id', ondelete='RESTRICT'), primary_key=True),
        sa.Column('employee_id', sa.Integer(), sa.ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('operation', sa.String(16), nullable=False),
        sa.Column('source_contract_id', sa.Integer(), sa.ForeignKey('contract.id', ondelete='RESTRICT'), nullable=True),
        sa.Column('result_contract_id', sa.Integer(), sa.ForeignKey('contract.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('source_signature', sa.String(64), nullable=False),
        sa.Column('before_terms', sa.JSON(), nullable=True),
        sa.Column('after_terms', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("operation IN ('sign','renew','amend','terminate')", name='contract_operation'))


def downgrade():
    raise RuntimeError('合同办理历史须保留，请使用已核对的备份恢复。')
