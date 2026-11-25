"""考勤豁免核对版本；原来源移除时仍保留历史，不执行豁免。"""
from alembic import op
import sqlalchemy as sa
revision='0044_exempt_review_version'
down_revision='0043_trip_daily_basis'
branch_labels=None
depends_on=None

def upgrade():
    op.create_table('attendance_exempt_version',
        sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('source_id',sa.Integer(),nullable=False),
        sa.Column('version',sa.Integer(),nullable=False),
        sa.Column('effective_from',sa.Date(),nullable=False),sa.Column('effective_to',sa.Date(),nullable=False),
        sa.Column('employee_ids',sa.JSON(),nullable=False),sa.Column('snapshot',sa.JSON(),nullable=False),
        sa.Column('references',sa.JSON(),nullable=False),
        sa.Column('digest',sa.String(64),nullable=False),sa.Column('created_by',sa.Integer(),nullable=False),
        sa.Column('created_at',sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False),
        sa.Column('updated_at',sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False),
        sa.UniqueConstraint('source_id','version',name='uq_exempt_source_version'),
        sa.CheckConstraint('version > 0 AND effective_to >= effective_from',name='ck_exempt_version_dates'))

def downgrade():
    raise RuntimeError('豁免核对草稿和历史需要保留，请先核对兼容性，不能直接删除版本表')
