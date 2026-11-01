"""显式启用的加班分钟规则与日报依据；历史不补写。"""
from alembic import op
import sqlalchemy as sa
revision='0025_overtime_execution'
down_revision='0024_rule_versions'
branch_labels=None
depends_on=None


def upgrade():
    op.create_table('overtime_execution_event',
        sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('version_id',sa.Integer(),sa.ForeignKey('attendance_rule_version.id',ondelete='RESTRICT'),nullable=False),
        sa.Column('action',sa.String(16),nullable=False),
        sa.Column('actor_id',sa.Integer(),nullable=False),
        sa.Column('created_at',sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False),
        sa.Column('updated_at',sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False))
    op.add_column('daily_attendance',sa.Column('overtime_basis',sa.JSON(),nullable=True))


def downgrade():
    op.drop_column('daily_attendance','overtime_basis')
    op.drop_table('overtime_execution_event')
