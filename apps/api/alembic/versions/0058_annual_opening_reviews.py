"""补充旧年度期初逐月来源的不可覆盖核对历史，旧工资和计划保留。"""
from alembic import op
import sqlalchemy as sa

revision = '0058_annual_opening_reviews'
down_revision = '0057_legacy_payroll_sources'
branch_labels = None
depends_on = None


def upgrade():
    # 仅增加原表约束，不更新旧计划字段或记录。
    op.create_unique_constraint('uq_annual_plan_employee_year_id', 'payroll_annual_plan', ['employee_id', 'year', 'id'])
    op.create_table('payroll_annual_opening_review',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('employee_id', sa.Integer(), sa.ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('year', sa.Integer(), nullable=False),
        sa.Column('plan_id', sa.Integer(), nullable=False),
        sa.Column('plan_digest', sa.String(64), nullable=False),
        sa.Column('opening_digest', sa.String(64), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('previous_id', sa.Integer(), nullable=True),
        sa.Column('previous_digest', sa.String(64), nullable=True),
        sa.Column('request_key', sa.String(128), nullable=False),
        sa.Column('reason', sa.Text(), nullable=False),
        sa.Column('sources', sa.JSON(), nullable=False),
        sa.Column('created_by', sa.Integer(), sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('digest', sa.String(64), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint('employee_id', 'request_key', name='uq_annual_opening_review_request'),
        sa.UniqueConstraint('employee_id', 'year', 'opening_digest', 'version', name='uq_annual_opening_review_version'),
        sa.UniqueConstraint('employee_id', 'year', 'opening_digest', 'id', name='uq_annual_opening_review_identity'),
        sa.UniqueConstraint('previous_id', name='uq_annual_opening_review_successor'),
        sa.ForeignKeyConstraint(['employee_id', 'year', 'plan_id'],
            ['payroll_annual_plan.employee_id', 'payroll_annual_plan.year', 'payroll_annual_plan.id'],
            ondelete='RESTRICT', name='fk_annual_opening_review_plan_owner'),
        sa.ForeignKeyConstraint(['employee_id', 'year', 'opening_digest', 'previous_id'],
            ['payroll_annual_opening_review.employee_id', 'payroll_annual_opening_review.year',
             'payroll_annual_opening_review.opening_digest', 'payroll_annual_opening_review.id'],
            ondelete='RESTRICT', name='fk_annual_opening_review_previous_owner'),
        sa.CheckConstraint('year BETWEEN 1900 AND 9998', name='ck_annual_opening_review_year'),
        sa.CheckConstraint('(version = 1 AND previous_id IS NULL AND previous_digest IS NULL) OR '
            '(version > 1 AND previous_id IS NOT NULL AND previous_digest IS NOT NULL)', name='ck_annual_opening_review_chain'),
        sa.CheckConstraint('length(request_key) > 0 AND length(reason) > 0', name='ck_annual_opening_review_text'))


def downgrade():
    raise RuntimeError('逐月来源核对历史须保留，请核对兼容恢复方案，不能删除记录')
