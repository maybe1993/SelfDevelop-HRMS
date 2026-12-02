"""新版审批画布按实际经过的步骤保存进度，旧申请保持原样。"""
from alembic import op
import sqlalchemy as sa

revision = '0076_canvas_progress'
down_revision = '0075_shift_punch_requirement'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('flow_instance', sa.Column('canvas_progress', sa.JSON(), nullable=True))


def downgrade():
    op.drop_column('flow_instance', 'canvas_progress')
