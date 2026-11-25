"""豁免全勤核对参数；旧版本保持空值和原摘要，不接执行。"""
from alembic import op
import sqlalchemy as sa
revision='0045_exempt_full_preview'
down_revision='0044_exempt_review_version'
branch_labels=None
depends_on=None

def upgrade():
    op.add_column('attendance_exempt_version',sa.Column('attendance_policy',sa.JSON(),nullable=True))

def downgrade():
    raise RuntimeError('豁免核对参数需要保留，请先核对兼容性，不能直接删除历史字段')
