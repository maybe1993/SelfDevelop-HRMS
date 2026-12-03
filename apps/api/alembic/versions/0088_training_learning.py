"""保留培训的分配任务、学习复核、签到、课件和证书。"""
from alembic import op
import sqlalchemy as sa

revision = '0088_training_learning'
down_revision = '0087_comprehensive_hours_settle'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'training_learning_plan_policy',
        sa.Column('plan_id', sa.Integer(), sa.ForeignKey('training_plan.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('check_in_starts_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('check_in_ends_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('certificate_enabled', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('certificate_requires_minutes', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('certificate_requires_check_in', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('certificate_requires_exam', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('changed_by', sa.Integer(), sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('changed_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            '(check_in_starts_at IS NULL AND check_in_ends_at IS NULL) OR '
            '(check_in_starts_at IS NOT NULL AND check_in_ends_at IS NOT NULL AND check_in_starts_at < check_in_ends_at)',
            name='training_learning_check_in_window',
        ),
        sa.CheckConstraint(
            'NOT certificate_enabled OR certificate_requires_minutes OR certificate_requires_check_in OR certificate_requires_exam',
            name='training_learning_certificate_has_condition',
        ),
    )
    op.create_table(
        'training_learning_assignment',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('enrollment_id', sa.Integer(), sa.ForeignKey('training_enrollment.id', ondelete='RESTRICT'),
                  nullable=False, unique=True),
        sa.Column('assigned_by', sa.Integer(), sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('assigned_on', sa.Date(), nullable=False),
        sa.Column('assigned_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('due_on', sa.Date(), nullable=False),
        sa.Column('target_minutes', sa.Integer(), nullable=False),
        sa.Column('requires_attendance', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('exam_required', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('completed_by', sa.Integer(), sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=True),
        sa.CheckConstraint('target_minutes > 0', name='training_learning_target_positive'),
        sa.CheckConstraint('due_on >= assigned_on', name='training_learning_due_after_assignment'),
        sa.CheckConstraint('(completed_at IS NULL) = (completed_by IS NULL)', name='training_learning_completion_actor'),
    )
    op.create_index('ix_training_learning_assignment_date', 'training_learning_assignment', ['assigned_on'])
    op.create_table(
        'training_learning_record',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('assignment_id', sa.Integer(), sa.ForeignKey('training_learning_assignment.id', ondelete='RESTRICT'),
                  nullable=False),
        sa.Column('study_on', sa.Date(), nullable=False),
        sa.Column('reported_minutes', sa.Integer(), nullable=False),
        sa.Column('detail', sa.Text(), nullable=False),
        sa.Column('submitted_by', sa.Integer(), sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('submitted_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('status', sa.String(16), nullable=False, server_default='pending'),
        sa.Column('effective_minutes', sa.Integer(), nullable=True),
        sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('reviewed_by', sa.Integer(), sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=True),
        sa.Column('review_note', sa.Text(), nullable=True),
        sa.CheckConstraint('reported_minutes BETWEEN 1 AND 1440', name='training_learning_reported_minutes'),
        sa.CheckConstraint("status IN ('pending','confirmed','rejected')", name='training_learning_record_status'),
        sa.CheckConstraint(
            "(status = 'confirmed' AND effective_minutes IS NOT NULL AND effective_minutes BETWEEN 1 AND reported_minutes) OR "
            "(status IN ('pending','rejected') AND effective_minutes IS NULL)",
            name='training_learning_effective_minutes',
        ),
        sa.CheckConstraint(
            "(status = 'pending' AND reviewed_at IS NULL AND reviewed_by IS NULL) OR "
            "(status <> 'pending' AND reviewed_at IS NOT NULL AND reviewed_by IS NOT NULL)",
            name='training_learning_review_identity',
        ),
    )
    op.create_index('ix_training_learning_records', 'training_learning_record', ['assignment_id', 'study_on'])
    op.create_index('uq_training_learning_one_day', 'training_learning_record', ['assignment_id', 'study_on'],
                    unique=True, postgresql_where=sa.text("status IN ('pending','confirmed')"))

    op.create_table(
        'training_check_in',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('enrollment_id', sa.Integer(), sa.ForeignKey('training_enrollment.id', ondelete='RESTRICT'),
                  nullable=False, unique=True),
        sa.Column('source', sa.String(16), nullable=False),
        sa.Column('attendance_on', sa.Date(), nullable=False),
        sa.Column('recorded_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('recorded_by', sa.Integer(), sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('note', sa.Text(), nullable=True),
        sa.CheckConstraint("source IN ('employee','administrator')", name='training_check_in_source'),
    )
    op.create_table(
        'training_certificate',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('enrollment_id', sa.Integer(), sa.ForeignKey('training_enrollment.id', ondelete='RESTRICT'),
                  nullable=False, unique=True),
        sa.Column('certificate_no', sa.String(40), nullable=False, unique=True),
        sa.Column('training_title', sa.String(128), nullable=False),
        sa.Column('employee_name', sa.String(128), nullable=False),
        sa.Column('effective_minutes', sa.Integer(), nullable=False),
        sa.Column('triggering_user_id', sa.Integer(), sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=True),
        sa.Column('issued_from', sa.String(32), nullable=False),
        sa.Column('issue_conditions', sa.JSON(), nullable=False),
        sa.Column('issued_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        'training_course_resource',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('course_id', sa.Integer(), sa.ForeignKey('training_course.id', ondelete='CASCADE'), nullable=False),
        sa.Column('title', sa.String(128), nullable=False),
        sa.Column('url', sa.String(2048), nullable=False),
        sa.Column('created_by', sa.Integer(), sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index('ix_training_course_resource_course_id', 'training_course_resource', ['course_id'])


def downgrade():
    op.drop_table('training_course_resource')
    op.drop_table('training_certificate')
    op.drop_table('training_check_in')
    op.drop_table('training_learning_record')
    op.drop_table('training_learning_assignment')
    op.drop_table('training_learning_plan_policy')
