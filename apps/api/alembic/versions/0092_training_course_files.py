"""课程可使用链接或上传文件；已撤下的资料保留原件。"""
from alembic import op
import sqlalchemy as sa

revision = '0092_training_course_files'
down_revision = '0091_attendance_period_review'
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column('training_course_resource', 'url', existing_type=sa.String(2048), nullable=True)
    for column in (
        sa.Column('filename', sa.String(255)), sa.Column('file_sha256', sa.String(64)),
        sa.Column('file_content', sa.LargeBinary()), sa.Column('withdrawn_at', sa.DateTime(timezone=True)),
    ):
        op.add_column('training_course_resource', column)
    op.create_check_constraint('training_resource_kind', 'training_course_resource',
        '(url IS NOT NULL AND filename IS NULL AND file_sha256 IS NULL AND file_content IS NULL) OR '
        '(url IS NULL AND filename IS NOT NULL AND file_sha256 IS NOT NULL AND file_content IS NOT NULL)')


def downgrade():
    conn = op.get_bind()
    if conn.scalar(sa.text('SELECT EXISTS (SELECT 1 FROM training_course_resource '
                           'WHERE filename IS NOT NULL OR withdrawn_at IS NOT NULL)')):
        raise RuntimeError('已有上传或撤下的课件。请先保存当前资料，再使用升级前的备份恢复。')
    op.drop_constraint('training_resource_kind', 'training_course_resource', type_='check')
    for column in ('withdrawn_at', 'file_content', 'file_sha256', 'filename'):
        op.drop_column('training_course_resource', column)
    op.alter_column('training_course_resource', 'url', existing_type=sa.String(2048), nullable=False)
