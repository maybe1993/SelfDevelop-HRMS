"""一份打卡文件使用同一份暂存资料与办理回执。"""
from alembic import op
import sqlalchemy as sa

revision = '0085_punch_import_file'
down_revision = '0084_schedule_change_approval'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'punch_import_file',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('owner_id', sa.Integer, nullable=False),
        sa.Column('file_sha256', sa.String(64), nullable=False),
        sa.Column('mapping_sha256', sa.String(64), nullable=False),
        sa.Column('source_system', sa.String(32), nullable=False),
        sa.Column('total_rows', sa.Integer, nullable=False),
        sa.Column('state', sa.String(16), nullable=False),
        sa.Column('report', sa.JSON),
        sa.Column('scope_ids', sa.JSON),
        sa.Column('needs_company', sa.Boolean, nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        'punch_import_chunk',
        sa.Column('file_id', sa.String(36), sa.ForeignKey('punch_import_file.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('chunk_no', sa.Integer, primary_key=True),
        sa.Column('digest', sa.String(64), nullable=False),
        sa.Column('rows', sa.JSON, nullable=True),
    )


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT EXISTS (SELECT 1 FROM punch_import_file)')):
        raise RuntimeError('已有打卡文件的上传或办理记录，请先备份并核对回退安排')
    op.drop_table('punch_import_chunk')
    op.drop_table('punch_import_file')
