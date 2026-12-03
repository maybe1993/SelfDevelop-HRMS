"""保留员工已收到的考勤摘要版本、回复和实际锁定决定。"""
from alembic import op
import sqlalchemy as sa

revision = '0091_attendance_period_review'
down_revision = '0090_training_performance'
branch_labels = None
depends_on = None


def _timestamps():
    return (
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def upgrade():
    op.create_table('attendance_period_review',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('employee_id', sa.Integer(), sa.ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('start_date', sa.Date(), nullable=False), sa.Column('end_date', sa.Date(), nullable=False),
        *_timestamps(),
        sa.UniqueConstraint('employee_id', 'start_date', 'end_date', name='uq_period_review_employee_dates'),
        sa.CheckConstraint('end_date >= start_date', name='period_review_dates'))
    op.create_table('attendance_period_revision',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('review_id', sa.Integer(), sa.ForeignKey('attendance_period_review.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('deadline', sa.Date(), nullable=False), sa.Column('summary', sa.JSON(), nullable=False),
        sa.Column('source_digest', sa.String(64), nullable=False), sa.Column('request_id', sa.String(36), nullable=False),
        sa.Column('previous_id', sa.Integer(), sa.ForeignKey('attendance_period_revision.id', ondelete='RESTRICT'), unique=True),
        sa.Column('actor_id', sa.Integer(), sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('reason', sa.String(300), nullable=False), *_timestamps(),
        sa.UniqueConstraint('actor_id', 'request_id', name='uq_period_revision_request'))
    op.create_index('ix_attendance_period_revision_review_id', 'attendance_period_revision', ['review_id'])
    op.create_table('attendance_period_response',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('revision_id', sa.Integer(), sa.ForeignKey('attendance_period_revision.id', ondelete='RESTRICT'), nullable=False, unique=True),
        sa.Column('actor_id', sa.Integer(), sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('action', sa.String(12), nullable=False), sa.Column('comment', sa.String(500)), *_timestamps(),
        sa.CheckConstraint("action IN ('confirmed','feedback')", name='period_response_action'))
    op.create_table('attendance_period_decision',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('revision_id', sa.Integer(), sa.ForeignKey('attendance_period_revision.id', ondelete='RESTRICT'), nullable=False, unique=True),
        sa.Column('response_id', sa.Integer(), sa.ForeignKey('attendance_period_response.id', ondelete='RESTRICT')),
        sa.Column('actor_id', sa.Integer(), sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('action', sa.String(12), nullable=False), sa.Column('reason', sa.String(300), nullable=False),
        sa.Column('lock_id', sa.Integer(), sa.ForeignKey('attendance_lock.id', ondelete='RESTRICT')),
        sa.Column('reused_lock', sa.Boolean(), nullable=False), *_timestamps(),
        sa.CheckConstraint("action IN ('lock','keep')", name='period_decision_action'),
        sa.CheckConstraint("(action = 'lock' AND lock_id IS NOT NULL) OR (action = 'keep' AND lock_id IS NULL)",
                           name='period_decision_lock_link'))


def downgrade():
    if op.get_bind().execute(sa.text('SELECT 1 FROM attendance_period_review LIMIT 1')).first():
        raise RuntimeError('已有员工考勤确认记录，需要保留原摘要、员工回复和经办决定，不能直接回退。')
    op.drop_table('attendance_period_decision')
    op.drop_table('attendance_period_response')
    op.drop_table('attendance_period_revision')
    op.drop_table('attendance_period_review')
