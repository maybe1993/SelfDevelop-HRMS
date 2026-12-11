"""在薪资方案保存折算天数的选择。"""
from alembic import op
import sqlalchemy as sa


revision = '0105_payroll_day_count'
down_revision = '0104_punch_tolerance'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('salary_scheme', sa.Column(
        'day_count_mode', sa.String(16), nullable=False, server_default='fixed_21_75',
    ))
    op.add_column('salary_scheme', sa.Column('work_calendar_id', sa.Integer))
    op.create_foreign_key(
        'fk_salary_scheme_work_calendar_id_work_calendar',
        'salary_scheme', 'work_calendar', ['work_calendar_id'], ['id'], ondelete='RESTRICT',
    )
    op.create_check_constraint(
        op.f('ck_salary_scheme_day_count_calendar'),
        'salary_scheme',
        "(day_count_mode = 'workdays' AND work_calendar_id IS NOT NULL) OR "
        "(day_count_mode IN ('fixed_21_75', 'calendar_days', 'scheduled_days') AND work_calendar_id IS NULL)",
    )


def downgrade():
    if op.get_bind().scalar(sa.text(
        "SELECT EXISTS (SELECT 1 FROM salary_scheme WHERE day_count_mode <> 'fixed_21_75')"
    )):
        raise RuntimeError('已有方案使用不同的工资折算天数，请使用升级前的备份恢复。')
    op.drop_constraint(op.f('ck_salary_scheme_day_count_calendar'), 'salary_scheme', type_='check')
    op.drop_constraint('fk_salary_scheme_work_calendar_id_work_calendar', 'salary_scheme', type_='foreignkey')
    op.drop_column('salary_scheme', 'work_calendar_id')
    op.drop_column('salary_scheme', 'day_count_mode')
