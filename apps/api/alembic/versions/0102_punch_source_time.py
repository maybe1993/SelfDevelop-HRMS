"""为打卡来源记录时间形式的历史版本。"""
from alembic import op
import sqlalchemy as sa


revision = '0102_punch_source_time'
down_revision = '0101_group_timezone_history'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'punch_source_time_version',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('source_system', sa.String(32), nullable=False),
        sa.Column('time_mode', sa.String(16), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('created_by_user_id', sa.Integer, sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.CheckConstraint("time_mode IN ('employee_local', 'beijing', 'explicit_offset')",
                           name='punch_source_time_mode'),
    )
    op.create_index('ix_punch_source_time_source_id', 'punch_source_time_version', ['source_system', 'id'])


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT EXISTS (SELECT 1 FROM punch_source_time_version)')):
        raise RuntimeError('已保存打卡来源时间设置，请使用升级前的备份恢复。')
    op.drop_table('punch_source_time_version')
