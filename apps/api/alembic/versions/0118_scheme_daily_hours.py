"""每个工资方案单独设置每日标准工时。既有方案仍用八小时。"""
from alembic import op
import sqlalchemy as sa

revision = '0118_scheme_daily_hours'
down_revision = '0117_prior_plan_reviews'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('salary_scheme', sa.Column(
        'daily_work_hours', sa.Numeric(4, 2), nullable=False, server_default='8.00'))
    op.create_check_constraint(op.f('ck_salary_scheme_daily_work_hours'), 'salary_scheme',
                               'daily_work_hours > 0 AND daily_work_hours <= 24')


def downgrade():
    if op.get_bind().scalar(sa.text(
        'SELECT EXISTS (SELECT 1 FROM salary_scheme WHERE daily_work_hours <> 8)'
    )):
        raise RuntimeError('已有工资方案采用不同的每日标准工时，请用升级前的备份恢复。')
    op.drop_constraint(op.f('ck_salary_scheme_daily_work_hours'), 'salary_scheme', type_='check')
    op.drop_column('salary_scheme', 'daily_work_hours')
