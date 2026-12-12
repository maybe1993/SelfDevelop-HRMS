"""薪资专员保存新计划时，可同时核对任职结束前的调薪。"""
from alembic import op
import sqlalchemy as sa

revision = '0117_prior_plan_reviews'
down_revision = '0116_declaration_exports'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('payroll_annual_plan', sa.Column('prior_reviews', sa.JSON(), nullable=True))


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT 1 FROM payroll_annual_plan WHERE prior_reviews IS NOT NULL LIMIT 1')):
        raise RuntimeError('已有原任期年度计划确认记录，请先核对恢复方案，保留这些记录。')
    op.drop_column('payroll_annual_plan', 'prior_reviews')
