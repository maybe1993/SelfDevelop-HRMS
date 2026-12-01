"""假别余额单位、申请步长和透支上限；旧额度仍按原值保存。"""
from alembic import op
import sqlalchemy as sa

revision = '0070_leave_balance_settings'
down_revision = '0070_payroll_insurance_basis'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('leave_type', sa.Column('balance_unit', sa.String(8)))
    op.add_column('leave_type', sa.Column('balance_step', sa.Numeric(12, 6)))
    op.add_column('leave_type', sa.Column('allow_overdraft', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column('leave_type', sa.Column('overdraft_limit', sa.Numeric(12, 6), nullable=False, server_default='0'))


def downgrade():
    raise RuntimeError('假期余额设置须保留，请从已核对的备份恢复。')
