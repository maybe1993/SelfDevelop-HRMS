"""规则核对版本：不转换或自动发布旧配置。"""
from alembic import op
import sqlalchemy as sa
revision='0024_rule_versions'
down_revision='0023_attendance_inputs'
branch_labels=None
depends_on=None


def upgrade():
    op.create_table('attendance_rule_version',
        sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('source_id',sa.Integer(),sa.ForeignKey('overtime_rule.id',ondelete='RESTRICT'),nullable=False),
        sa.Column('version',sa.Integer(),nullable=False),
        sa.Column('effective_from',sa.Date(),nullable=False),
        sa.Column('effective_to',sa.Date(),nullable=False),
        sa.Column('snapshot',sa.JSON(),nullable=False),
        sa.Column('digest',sa.String(64),nullable=False),
        sa.Column('created_by',sa.Integer(),nullable=False),
        sa.Column('created_at',sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False),
        sa.Column('updated_at',sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False),
        sa.UniqueConstraint('source_id','version',name='uq_att_rule_source_version'))


def downgrade():
    op.drop_table('attendance_rule_version')
