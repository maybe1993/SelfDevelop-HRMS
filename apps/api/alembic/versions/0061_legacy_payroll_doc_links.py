"""外部原工资与实际保管原件的追加关联，旧工资和来源原样保留。"""
from alembic import op
import sqlalchemy as sa

revision = '0061_legacy_payroll_doc_links'
down_revision = '0060_training_reservations'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('legacy_payroll_document_link',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('wage_version_id', sa.Integer(), sa.ForeignKey('legacy_payroll_wage_version.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('wage_id', sa.Integer(), sa.ForeignKey('legacy_payroll_wage.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('employee_id', sa.Integer(), sa.ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('source_digest', sa.String(64), nullable=False),
        sa.Column('document_id', sa.Uuid(), sa.ForeignKey('payroll_source_document.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('document_digest', sa.String(64), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('previous_id', sa.Integer(), sa.ForeignKey('legacy_payroll_document_link.id', ondelete='RESTRICT'), nullable=True),
        sa.Column('previous_digest', sa.String(64), nullable=True),
        sa.Column('positions', sa.JSON(), nullable=False),
        sa.Column('evidence', sa.JSON(), nullable=False),
        sa.Column('request_key', sa.String(128), nullable=False),
        sa.Column('reason', sa.Text(), nullable=False),
        sa.Column('created_by', sa.Integer(), sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('digest', sa.String(64), nullable=False),
        sa.UniqueConstraint('wage_version_id', 'version', name='uq_lp_doc_link_version'),
        sa.UniqueConstraint('request_key', name='uq_lp_doc_link_request'),
        sa.UniqueConstraint('previous_id', name='uq_lp_doc_link_successor'),
        sa.UniqueConstraint('wage_version_id', 'id', name='uq_lp_doc_link_source_owner'),
        sa.UniqueConstraint('wage_id', 'document_digest', 'id', name='uq_lp_doc_link_wage_owner'),
        sa.ForeignKeyConstraint(['wage_version_id', 'previous_id'],
            ['legacy_payroll_document_link.wage_version_id', 'legacy_payroll_document_link.id'],
            ondelete='RESTRICT', name='fk_lp_doc_link_previous_owner'),
        sa.CheckConstraint('(version = 1 AND previous_id IS NULL AND previous_digest IS NULL) OR '
            '(version > 1 AND previous_id IS NOT NULL AND previous_digest IS NOT NULL)', name='ck_lp_doc_link_chain'))
    op.create_index('ix_legacy_payroll_document_link_wage_version_id', 'legacy_payroll_document_link', ['wage_version_id'])
    op.create_table('legacy_payroll_document_cell',
        sa.Column('document_digest', sa.String(64), sa.ForeignKey('payroll_source_blob.digest', ondelete='RESTRICT'), primary_key=True),
        sa.Column('sheet_index', sa.Integer(), primary_key=True),
        sa.Column('coordinate', sa.String(12), primary_key=True),
        sa.Column('wage_id', sa.Integer(), sa.ForeignKey('legacy_payroll_wage.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('first_link_id', sa.Integer(), sa.ForeignKey('legacy_payroll_document_link.id', ondelete='RESTRICT'), nullable=False),
        sa.ForeignKeyConstraint(['wage_id', 'document_digest', 'first_link_id'],
            ['legacy_payroll_document_link.wage_id', 'legacy_payroll_document_link.document_digest', 'legacy_payroll_document_link.id'],
            ondelete='RESTRICT', name='fk_lp_doc_cell_link_owner'),
        sa.CheckConstraint("sheet_index >= 0 AND coordinate ~ '^[A-Z]{1,3}[1-9][0-9]{0,6}$'", name='ck_lp_doc_cell_position'))


def downgrade():
    raise RuntimeError('原工资原件关联及更正历史须保留，请先核对备份恢复方案。')
