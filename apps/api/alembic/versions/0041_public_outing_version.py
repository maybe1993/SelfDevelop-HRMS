"""公出规则核对版本；不启用、不接计算，不改写旧配置。"""
from alembic import op
import sqlalchemy as sa
revision='0041_public_outing_version'
down_revision='0040_public_outing_source'
branch_labels=None
depends_on=None

def upgrade():
    op.create_table('public_outing_rule_version',
        sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('source_id',sa.Integer(),sa.ForeignKey('outing_rule.id',ondelete='RESTRICT'),nullable=False),
        sa.Column('version',sa.Integer(),nullable=False),
        sa.Column('effective_from',sa.Date(),nullable=False),sa.Column('effective_to',sa.Date(),nullable=False),
        sa.Column('employee_ids',sa.JSON(),nullable=False),sa.Column('snapshot',sa.JSON(),nullable=False),
        sa.Column('digest',sa.String(64),nullable=False),sa.Column('created_by',sa.Integer(),nullable=False),
        sa.Column('created_at',sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False),
        sa.Column('updated_at',sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False),
        sa.UniqueConstraint('source_id','version',name='uq_public_outing_source_version'),
        sa.CheckConstraint('version > 0 AND effective_to >= effective_from',name='ck_public_outing_version_dates'))

def downgrade():
    raise RuntimeError('公出核对草稿和历史需要保留，请先核对兼容性，不能直接删除版本表')
