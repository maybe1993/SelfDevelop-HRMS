"""日报保留排班与打卡归属依据；历史结果不自动补写。"""
from alembic import op
import sqlalchemy as sa
revision='0028_assignment_basis'
down_revision='0027_day_ownership'
branch_labels=None
depends_on=None


def upgrade():
    op.add_column('daily_attendance',sa.Column('day_ownership_basis',sa.JSON(),nullable=True))


def downgrade():
    op.drop_column('daily_attendance','day_ownership_basis')
