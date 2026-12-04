"""分别保存打卡真实时刻和已确认的排班归属。"""
from alembic import op
import sqlalchemy as sa


revision = '0103_punch_time_basis'
down_revision = '0102_punch_source_time'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('punch_record', sa.Column('occurred_at', sa.DateTime(timezone=True)))
    op.add_column('punch_record', sa.Column('source_time_raw', sa.String(64)))
    op.add_column('punch_record', sa.Column('source_time_policy_id', sa.Integer))
    op.add_column('punch_record', sa.Column('group_timezone_history_id', sa.Integer))
    op.add_column('punch_record', sa.Column('source_utc_offset_minutes', sa.Integer))
    op.add_column('punch_record', sa.Column('local_timezone', sa.String(64)))
    op.create_foreign_key('fk_punch_record_source_time_policy_id', 'punch_record', 'punch_source_time_version',
                          ['source_time_policy_id'], ['id'], ondelete='RESTRICT')
    op.create_foreign_key('fk_punch_record_group_timezone_history_id', 'punch_record', 'attendance_group_timezone_history',
                          ['group_timezone_history_id'], ['id'], ondelete='RESTRICT')


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT EXISTS (SELECT 1 FROM punch_record WHERE occurred_at IS NOT NULL)')):
        raise RuntimeError('已保存打卡实际时刻，请使用升级前的备份恢复。')
    op.drop_constraint('fk_punch_record_group_timezone_history_id', 'punch_record', type_='foreignkey')
    op.drop_constraint('fk_punch_record_source_time_policy_id', 'punch_record', type_='foreignkey')
    for column in ('local_timezone', 'source_utc_offset_minutes', 'group_timezone_history_id',
                   'source_time_policy_id', 'source_time_raw', 'occurred_at'):
        op.drop_column('punch_record', column)
