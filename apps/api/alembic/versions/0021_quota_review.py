"""历史额度人工核对记录；不自动变动旧账。"""
from alembic import op
import sqlalchemy as sa
revision = '0021_quota_review'
down_revision = '0020_leave_usage'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('leave_quota_review',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('quota_id', sa.Integer(), sa.ForeignKey('leave_quota.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('actor_id', sa.Integer(), sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('historical_days', sa.Numeric(12, 6), nullable=False),
        sa.Column('history_fingerprint', sa.String(64), nullable=False),
        sa.Column('preview_token', sa.String(64), nullable=False),
        sa.Column('reason', sa.Text(), nullable=False),
        sa.Column('evidence', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint('quota_id', 'preview_token', name='uq_quota_review_preview'))
    op.create_index('ix_leave_quota_review_quota_id', 'leave_quota_review', ['quota_id'])


def downgrade():
    op.drop_table('leave_quota_review')
