"""从本版起保留 HR 直接修改合同的条款。"""
from alembic import op
import sqlalchemy as sa

revision = '0065_contract_manual_change'
down_revision = '0064_contract_approval_effect'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('contract_manual_change',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('contract_id', sa.Integer(), sa.ForeignKey('contract.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('operator_id', sa.Integer(), sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('before_terms', sa.JSON(), nullable=False),
        sa.Column('after_terms', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False))
    op.create_index('ix_contract_manual_change_contract_id', 'contract_manual_change', ['contract_id'])
    op.create_index('ix_contract_approval_effect_source', 'contract_approval_effect', ['source_contract_id'])
    op.create_index('ix_contract_approval_effect_result', 'contract_approval_effect', ['result_contract_id'])


def downgrade():
    raise RuntimeError('合同变更的原条款须保留，请使用已核对的备份恢复。')
