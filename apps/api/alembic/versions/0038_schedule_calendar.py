"""明确启用日历排班限制，旧合规配置不自动启用。"""
from alembic import op
import sqlalchemy as sa
revision = '0038_schedule_calendar'
down_revision = '0037_schedule_period_warning'
branch_labels = None
depends_on = None


def upgrade():
    def stamps():
        return [sa.Column('created_at',sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False),
                sa.Column('updated_at',sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False)]
    op.create_table('schedule_calendar_version',sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('source_id',sa.Integer(),sa.ForeignKey('schedule_compliance.id',ondelete='RESTRICT'),nullable=False),
        sa.Column('calendar_id',sa.Integer(),sa.ForeignKey('work_calendar.id',ondelete='RESTRICT'),nullable=False),sa.Column('version',sa.Integer(),nullable=False),sa.Column('start_date',sa.Date(),nullable=False),
        sa.Column('end_date',sa.Date(),nullable=False),sa.Column('employee_ids',sa.JSON(),nullable=False),
        sa.Column('snapshot',sa.JSON(),nullable=False),sa.Column('digest',sa.String(64),nullable=False),
        sa.Column('created_by',sa.Integer(),nullable=False),*stamps(),
        sa.UniqueConstraint('source_id','version',name='uq_calendar_source_version'))
    op.create_table('schedule_calendar_event',sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('version_id',sa.Integer(),sa.ForeignKey('schedule_calendar_version.id',ondelete='RESTRICT'),nullable=False),
        sa.Column('action',sa.String(16),nullable=False),sa.Column('actor_id',sa.Integer(),nullable=False),
        sa.Column('reason',sa.String(300),nullable=False),*stamps())


def downgrade():
    raise RuntimeError('排班检查版本需要保留审计记录，请先核对兼容性，不能直接降级')
