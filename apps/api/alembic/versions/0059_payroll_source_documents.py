"""保存 Excel 和 CSV 原工资文件，保留旧工资、来源记录和已签名的核对记录。"""
import sqlalchemy as sa
from alembic import op

revision = '0059_payroll_source_documents'
down_revision = '0058_annual_opening_reviews'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('payroll_source_blob',
        sa.Column('digest', sa.String(64), primary_key=True),
        sa.Column('byte_count', sa.Integer(), nullable=False),
        sa.Column('content', sa.LargeBinary(), nullable=False),
        sa.CheckConstraint('byte_count > 0 AND byte_count <= 20971520 AND byte_count = octet_length(content)',
                           name='source_blob_length'))
    op.create_table('payroll_source_document',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('blob_digest', sa.String(64), sa.ForeignKey('payroll_source_blob.digest', ondelete='RESTRICT'), nullable=False),
        sa.Column('original_name', sa.String(255), nullable=False),
        sa.Column('file_format', sa.String(8), nullable=False),
        sa.Column('request_key', sa.Uuid(), nullable=False),
        sa.Column('created_by', sa.Integer(), sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint('created_by', 'request_key', name='uq_payroll_document_actor_request'),
        sa.CheckConstraint("file_format IN ('xlsx', 'xls', 'csv')", name='source_document_format'))


def downgrade():
    raise RuntimeError('请先备份并核对原工资文件，再按恢复方案处理。')
