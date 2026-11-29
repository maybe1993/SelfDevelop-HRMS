"""计件资料、独立审核和工资采用依据；不补写旧工资。"""
from alembic import op
import sqlalchemy as sa

revision = '0050_piecework_sources'
down_revision = '0049_lock_closing_basis'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('payroll_piecework_sheet',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('employee_id', sa.Integer(), sa.ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('period', sa.String(7), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint('employee_id', 'period', name='uq_piecework_employee_period'))
    op.create_table('payroll_piecework_version',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('sheet_id', sa.Integer(), sa.ForeignKey('payroll_piecework_sheet.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('previous_version_id', sa.Integer(), sa.ForeignKey('payroll_piecework_version.id', ondelete='RESTRICT'), nullable=True),
        sa.Column('request_key', sa.String(100), nullable=False),
        sa.Column('created_by', sa.Integer(), sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('source_type', sa.String(16), nullable=False),
        sa.Column('reason', sa.Text(), nullable=False),
        sa.Column('lines', sa.JSON(), nullable=False),
        sa.Column('amount', sa.Numeric(18, 4), nullable=False),
        sa.Column('digest', sa.String(64), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint('sheet_id', 'version', name='uq_piecework_sheet_version'),
        sa.UniqueConstraint('request_key', name='uq_piecework_request'))
    op.create_table('payroll_piecework_review',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('version_id', sa.Integer(), sa.ForeignKey('payroll_piecework_version.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('actor_id', sa.Integer(), sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('action', sa.String(16), nullable=False),
        sa.Column('reason', sa.Text(), nullable=False),
        sa.Column('version_digest', sa.String(64), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint('version_id', name='uq_piecework_review_version'))
    op.add_column('payroll_detail', sa.Column('piecework_payroll_basis', sa.JSON(none_as_null=True), nullable=True))


def downgrade():
    raise RuntimeError('计件提交、审核和工资依据需要保留，请先核对兼容回退方案')
