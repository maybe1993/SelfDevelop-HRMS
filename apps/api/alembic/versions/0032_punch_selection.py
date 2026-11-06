"""保存普通出勤选卡依据。"""
from alembic import op
import sqlalchemy as sa

revision = '0032_punch_selection'
down_revision = '0031_punch_correction'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('daily_attendance', sa.Column('punch_selection_basis', sa.JSON(), nullable=True))


def downgrade():
    op.drop_column('daily_attendance', 'punch_selection_basis')
