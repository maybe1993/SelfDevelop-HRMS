"""旧年度款与待扣款接续，不推定旧工资已经发过哪些款。"""
from alembic import op
import sqlalchemy as sa

revision='0054_annual_opening_balance'
down_revision='0053_annual_payroll_records'
branch_labels=None
depends_on=None


def upgrade():
    op.add_column('payroll_annual_plan',sa.Column('opening_balance',sa.JSON(none_as_null=True),nullable=True))


def downgrade():
    raise RuntimeError('年度款接续依据须保留，请先核对兼容恢复方案')
