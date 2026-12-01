"""调休假别的清零周期。已转入的余额保留原截止日。"""
from alembic import op
import sqlalchemy as sa

revision = '0072_comp_expiry_policy'
down_revision = '0071_overtime_leave_credit'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('leave_type', sa.Column('comp_expiry_mode', sa.String(20)))
    op.add_column('leave_type', sa.Column('comp_expiry_month', sa.Integer()))
    op.add_column('leave_type', sa.Column('comp_expiry_anchor_year', sa.Integer()))


def downgrade():
    raise RuntimeError('调休的清零设置须保留，请从已核对的备份恢复。')
