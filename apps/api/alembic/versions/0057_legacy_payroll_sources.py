"""外部原工资身份、员工对应关系及核对历史；不改旧工资。"""
from alembic import op
import sqlalchemy as sa

revision = '0057_legacy_payroll_sources'
down_revision = '0056_annual_recovery'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('legacy_payroll_employee',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('source_system', sa.String(128), nullable=False),
        sa.Column('employee_key', sa.String(128), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint('source_system', 'employee_key', name='uq_lp_employee_identity'))
    op.create_table('legacy_payroll_employee_version',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('mapping_id', sa.Integer(), sa.ForeignKey('legacy_payroll_employee.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('employee_id', sa.Integer(), sa.ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('mapping_reference', sa.Text(), nullable=False),
        sa.Column('reason', sa.Text(), nullable=False),
        sa.Column('request_key', sa.String(128), nullable=False),
        sa.Column('previous_digest', sa.String(64), nullable=True),
        sa.Column('digest', sa.String(64), nullable=False),
        sa.Column('created_by', sa.Integer(), sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('mapping_id', 'version', name='uq_lp_employee_version'),
        sa.UniqueConstraint('request_key', name='uq_lp_employee_request'),
        sa.CheckConstraint('version > 0', name='ck_lp_employee_version'))
    op.create_index('ix_lp_employee_version_employee', 'legacy_payroll_employee_version', ['employee_id', 'mapping_id'])
    op.create_table('legacy_payroll_wage',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('mapping_id', sa.Integer(), sa.ForeignKey('legacy_payroll_employee.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('wage_key', sa.String(128), nullable=False),
        sa.Column('original_identity', sa.JSON(), nullable=False),
        sa.Column('canonical_key', sa.String(64), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint('mapping_id', 'wage_key', name='uq_lp_wage_identity'),
        sa.UniqueConstraint('canonical_key', name='uq_lp_wage_canonical'))
    op.create_table('legacy_payroll_wage_version',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('wage_id', sa.Integer(), sa.ForeignKey('legacy_payroll_wage.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('employee_id', sa.Integer(), sa.ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('mapping_version_id', sa.Integer(), sa.ForeignKey('legacy_payroll_employee_version.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('period', sa.String(7), nullable=False),
        sa.Column('document_key', sa.String(64), nullable=False),
        sa.Column('gross_income', sa.Numeric(18, 2), nullable=False),
        sa.Column('net_paid', sa.Numeric(18, 2), nullable=False),
        sa.Column('annual_income', sa.Numeric(18, 2), nullable=False),
        sa.Column('income_tax', sa.Numeric(18, 2), nullable=False),
        sa.Column('si_employee', sa.Numeric(18, 2), nullable=False),
        sa.Column('hf_employee', sa.Numeric(18, 2), nullable=False),
        sa.Column('snapshot', sa.JSON(), nullable=False),
        sa.Column('request_key', sa.String(128), nullable=False),
        sa.Column('previous_digest', sa.String(64), nullable=True),
        sa.Column('digest', sa.String(64), nullable=False),
        sa.Column('created_by', sa.Integer(), sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('wage_id', 'version', name='uq_lp_wage_version'),
        sa.UniqueConstraint('request_key', name='uq_lp_wage_request'),
        sa.CheckConstraint('version > 0', name='ck_lp_wage_version'),
        sa.CheckConstraint('gross_income >= 0 AND net_paid >= 0 AND annual_income >= 0 '
            'AND income_tax >= 0 AND si_employee >= 0 AND hf_employee >= 0', name='ck_lp_wage_nonnegative'))
    op.create_index('ix_lp_wage_version_employee_period', 'legacy_payroll_wage_version', ['employee_id', 'period'])
    op.create_index('ix_lp_wage_version_document', 'legacy_payroll_wage_version', ['document_key'])


def downgrade():
    raise RuntimeError('外部原工资及员工对应历史须保留，请先核对兼容恢复方案，不能删除记录')
