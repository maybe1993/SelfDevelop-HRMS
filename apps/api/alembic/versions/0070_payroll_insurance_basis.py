"""记录工资试算采用的参保月份、办理记录、基数及金额，旧工资留空。"""
from alembic import op
import sqlalchemy as sa

revision = '0070_payroll_insurance_basis'
down_revision = '0069_insurance_monthly_changes'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('payroll_detail', sa.Column('insurance_basis', sa.JSON(), nullable=True))


def downgrade():
    raise RuntimeError('工资采用的参保记录须保留，请从已核对的备份恢复。')
