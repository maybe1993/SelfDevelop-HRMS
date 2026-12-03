"""Personnel attachment custody, explicit employee visibility and download audit."""
import sqlalchemy as sa
from alembic import op

revision = '0094_personnel_attachments'
down_revision = '0093_supplemental_coverage'
branch_labels = None
depends_on = None

PERMISSIONS = (
    ('employee:personnel_attachment_read', '查看人事档案附件'),
    ('employee:personnel_attachment_upload', '上传人事档案附件'),
)


def upgrade():
    op.create_table('personnel_attachment',
        sa.Column('id', sa.Uuid, primary_key=True),
        sa.Column('employee_id', sa.Integer, sa.ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('uploaded_by', sa.Integer, sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('filename', sa.String(180), nullable=False),
        sa.Column('media_type', sa.String(32), nullable=False),
        sa.Column('size_bytes', sa.Integer, nullable=False),
        sa.Column('sha256', sa.String(64), nullable=False),
        sa.Column('visible_to_employee', sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column('content', sa.LargeBinary, nullable=False),
        sa.UniqueConstraint('employee_id', 'filename', 'sha256', name='uq_personnel_attachment_file'),
        sa.CheckConstraint('size_bytes BETWEEN 1 AND 16777216 AND size_bytes = octet_length(content)',
                           name='personnel_attachment_size'))
    op.create_index('ix_personnel_attachment_employee_created', 'personnel_attachment', ['employee_id','created_at','id'])
    op.create_table('personnel_attachment_download',
        sa.Column('id', sa.BigInteger, primary_key=True),
        sa.Column('attachment_id', sa.Uuid, sa.ForeignKey('personnel_attachment.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('user_id', sa.Integer, sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('access_as', sa.String(16), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("access_as IN ('hr', 'employee')", name='personnel_attachment_download_role'))
    op.create_index('ix_personnel_attachment_download_attachment_id', 'personnel_attachment_download', ['attachment_id'])
    for code, name in PERMISSIONS:
        op.get_bind().execute(sa.text("INSERT INTO permission (code, name, module) VALUES (:code,:name,'employee') "
                                      "ON CONFLICT (code) DO NOTHING"), {'code':code, 'name':name})


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT EXISTS (SELECT 1 FROM personnel_attachment)')):
        raise RuntimeError('已有员工档案附件与查阅记录，请保存资料后用升级前的备份恢复。')
    for code, _ in PERMISSIONS:
        op.get_bind().execute(sa.text('DELETE FROM permission WHERE code=:code'), {'code':code})
    op.drop_table('personnel_attachment_download')
    op.drop_table('personnel_attachment')
