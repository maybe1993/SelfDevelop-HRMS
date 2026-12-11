"""保留病假工资核对版本和算薪采用的病假依据。"""
from alembic import op
import sqlalchemy as sa


revision = '0109_sick_leave_payroll_review'
down_revision = '0108_payroll_reopen_revision'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('payroll_detail', sa.Column('sick_leave_pay_basis', sa.JSON(none_as_null=True), nullable=True))
    op.create_table(
        'sick_leave_payroll_review',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('detail_id', sa.Integer(), sa.ForeignKey('payroll_detail.id', ondelete='CASCADE'), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('quote_ref', sa.String(64), nullable=False),
        sa.Column('reviewed_days', sa.JSON(none_as_null=True), nullable=False),
        sa.Column('actor_id', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint('detail_id', 'version', name='uq_sick_leave_payroll_review_detail_version'),
        sa.CheckConstraint('version > 0', name=op.f('ck_sick_leave_payroll_review_positive_version')),
        sa.CheckConstraint("quote_ref ~ '^[0-9a-f]{64}$'", name=op.f('ck_sick_leave_payroll_review_quote_ref_format')),
        sa.CheckConstraint("json_typeof(reviewed_days) = 'array'", name=op.f('ck_sick_leave_payroll_review_reviewed_days_array')),
        sa.CheckConstraint('actor_id > 0', name=op.f('ck_sick_leave_payroll_review_positive_actor')),
    )


def downgrade():
    if op.get_bind().scalar(sa.text(
        'SELECT EXISTS (SELECT 1 FROM sick_leave_payroll_review) '
        'OR EXISTS (SELECT 1 FROM payroll_detail WHERE sick_leave_pay_basis IS NOT NULL)'
    )):
        raise RuntimeError('已有病假工资核对或算薪依据，请先核对并保留现有记录。')
    op.drop_table('sick_leave_payroll_review')
    op.drop_column('payroll_detail', 'sick_leave_pay_basis')
