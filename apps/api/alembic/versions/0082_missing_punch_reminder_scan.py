"""保留每天缺卡提醒的检查进度，支持重启后继续。"""
from alembic import op
import sqlalchemy as sa

revision = '0082_missing_punch_reminder_scan'
down_revision = '0081_training_reminders'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('missing_punch_reminder_scan',
        sa.Column('scan_date', sa.Date, primary_key=True),
        sa.Column('last_id', sa.Integer, nullable=False),
        sa.Column('pending', sa.Boolean, nullable=False),
        sa.Column('finished', sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column('retry_at', sa.DateTime(timezone=True)))


def downgrade():
    op.drop_table('missing_punch_reminder_scan')
