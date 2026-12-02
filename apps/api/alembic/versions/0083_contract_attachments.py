"""已签署合同附件及查阅记录，旧合同地址继续按原样保留。"""
import sqlalchemy as sa
from alembic import op

revision = '0083_contract_attachments'
down_revision = '0082_missing_punch_reminder_scan'
branch_labels = None
depends_on = None

PERMISSIONS = (
    ('employee:contract_attachment_read', '查看合同原件'),
    ('employee:contract_attachment_upload', '上传合同原件'),
)


def upgrade():
    op.create_table('contract_attachment',
        sa.Column('id', sa.Uuid, primary_key=True),
        sa.Column('contract_id', sa.Integer, sa.ForeignKey('contract.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('employee_id', sa.Integer, sa.ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('uploaded_by', sa.Integer, sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('filename', sa.String(180), nullable=False),
        sa.Column('media_type', sa.String(32), nullable=False),
        sa.Column('size_bytes', sa.Integer, nullable=False),
        sa.Column('sha256', sa.String(64), nullable=False),
        sa.Column('content', sa.LargeBinary, nullable=False),
        sa.UniqueConstraint('contract_id', 'sha256', name='uq_contract_attachment_content'),
        sa.CheckConstraint('size_bytes BETWEEN 1 AND 16777216 AND size_bytes = octet_length(content)',
                           name='contract_attachment_size'))
    op.create_table('contract_attachment_download',
        sa.Column('id', sa.BigInteger, primary_key=True),
        sa.Column('attachment_id', sa.Uuid, sa.ForeignKey('contract_attachment.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('user_id', sa.Integer, sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('access_as', sa.String(16), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
    op.create_index('ix_contract_attachment_download_attachment_id', 'contract_attachment_download', ['attachment_id'])
    for code, name in PERMISSIONS:
        op.get_bind().execute(sa.text('INSERT INTO permission (code, name, module) VALUES (:code,:name,\'employee\') '
                                      'ON CONFLICT (code) DO NOTHING'), {'code': code, 'name': name})


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT EXISTS (SELECT 1 FROM contract_attachment)')):
        raise RuntimeError('已有合同原件和查阅记录，请从升级前备份恢复。')
    for code, _ in PERMISSIONS:
        op.get_bind().execute(sa.text('DELETE FROM permission WHERE code=:code'), {'code': code})
    op.drop_table('contract_attachment_download')
    op.drop_table('contract_attachment')
