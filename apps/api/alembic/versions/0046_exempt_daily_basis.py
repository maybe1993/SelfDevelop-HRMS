"""豁免考勤依据；旧日报保留空值，不计入出勤工资。"""
from alembic import op
import sqlalchemy as sa
revision='0046_exempt_daily_basis'
down_revision='0045_exempt_full_preview'
branch_labels=None
depends_on=None

def upgrade():
    op.add_column('daily_attendance',sa.Column('exempt_result',sa.JSON(),nullable=True))
    op.add_column('daily_attendance',sa.Column('exempt_basis',sa.JSON(),nullable=True))
    op.add_column('attendance_month_summary',sa.Column('exempt_summary',sa.JSON(),nullable=True))
    op.create_table('exempt_execution_version',
        sa.Column('id',sa.Integer(),primary_key=True),sa.Column('name',sa.String(100),nullable=False),
        sa.Column('replaces_id',sa.Integer(),sa.ForeignKey('exempt_execution_version.id',ondelete='RESTRICT'),nullable=True),
        sa.Column('rule_version_id',sa.Integer(),sa.ForeignKey('attendance_exempt_version.id',ondelete='RESTRICT'),nullable=False),
        sa.Column('day_version_id',sa.Integer(),sa.ForeignKey('attendance_day_version.id',ondelete='RESTRICT'),nullable=False),
        sa.Column('day_event_id',sa.Integer(),sa.ForeignKey('attendance_day_event.id',ondelete='RESTRICT'),nullable=False),
        sa.Column('employee_ids',sa.JSON(),nullable=False),sa.Column('start_date',sa.Date(),nullable=False),sa.Column('end_date',sa.Date(),nullable=False),
        sa.Column('snapshot',sa.JSON(),nullable=False),sa.Column('digest',sa.String(64),nullable=False),sa.Column('created_by',sa.Integer(),nullable=False),
        sa.Column('created_at',sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False),sa.Column('updated_at',sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False),
        sa.CheckConstraint('end_date >= start_date',name='ck_exempt_execution_dates'))
    op.create_table('exempt_execution_event',sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('version_id',sa.Integer(),sa.ForeignKey('exempt_execution_version.id',ondelete='RESTRICT'),nullable=False),
        sa.Column('action',sa.String(16),nullable=False),sa.Column('reason',sa.String(500),nullable=False),sa.Column('actor_id',sa.Integer(),nullable=False),
        sa.Column('created_at',sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False),sa.Column('updated_at',sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False),
        sa.CheckConstraint("action IN ('enabled','stopped')",name='ck_exempt_execution_action'))

def downgrade():
    raise RuntimeError('豁免考勤方案、启停历史与日报依据需要保留，不能直接删除新表或字段；请先核对兼容回退方案')
