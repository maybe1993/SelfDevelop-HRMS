"""保留工资试算采用的实际分段，旧工资金额保留。"""
from alembic import op
import sqlalchemy as sa

revision = '0067_payroll_salary_rate_basis'
down_revision = '0066_salary_adjust_approval'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('payroll_detail', sa.Column('salary_rate_basis', sa.JSON(), nullable=True))


def downgrade():
    raise RuntimeError('工资试算的分段依据须保留，请从已核对的备份恢复。')
