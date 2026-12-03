"""培训任务、经复核的学习记录、签到和已签发证书。"""
from datetime import date, datetime

from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, JSON, LargeBinary, String, Text, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class TrainingLearningPlanPolicy(Base):
    __tablename__ = 'training_learning_plan_policy'
    __table_args__ = (
        CheckConstraint(
            '(check_in_starts_at IS NULL AND check_in_ends_at IS NULL) OR '
            '(check_in_starts_at IS NOT NULL AND check_in_ends_at IS NOT NULL AND check_in_starts_at < check_in_ends_at)',
            name='training_learning_check_in_window',
        ),
        CheckConstraint(
            'NOT certificate_enabled OR certificate_requires_minutes OR certificate_requires_check_in OR certificate_requires_exam',
            name='training_learning_certificate_has_condition',
        ),
    )

    plan_id: Mapped[int] = mapped_column(ForeignKey('training_plan.id', ondelete='CASCADE'), primary_key=True)
    check_in_starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    check_in_ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    certificate_enabled: Mapped[bool] = mapped_column(Boolean, server_default=text('false'))
    certificate_requires_minutes: Mapped[bool] = mapped_column(Boolean, server_default=text('false'))
    certificate_requires_check_in: Mapped[bool] = mapped_column(Boolean, server_default=text('false'))
    certificate_requires_exam: Mapped[bool] = mapped_column(Boolean, server_default=text('false'))
    changed_by: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'))
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TrainingLearningAssignment(Base):
    __tablename__ = 'training_learning_assignment'
    __table_args__ = (
        CheckConstraint('target_minutes > 0', name='training_learning_target_positive'),
        CheckConstraint('due_on >= assigned_on', name='training_learning_due_after_assignment'),
        CheckConstraint('(completed_at IS NULL) = (completed_by IS NULL)', name='training_learning_completion_actor'),
        Index('ix_training_learning_assignment_date', 'assigned_on'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    enrollment_id: Mapped[int] = mapped_column(ForeignKey('training_enrollment.id', ondelete='RESTRICT'), unique=True)
    assigned_by: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'))
    assigned_on: Mapped[date] = mapped_column(Date)
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    due_on: Mapped[date] = mapped_column(Date)
    target_minutes: Mapped[int] = mapped_column(Integer)
    requires_attendance: Mapped[bool] = mapped_column(Boolean, server_default=text('false'))
    exam_required: Mapped[bool] = mapped_column(Boolean, server_default=text('false'))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_by: Mapped[int | None] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'))


class TrainingLearningRecord(Base):
    __tablename__ = 'training_learning_record'
    __table_args__ = (
        CheckConstraint('reported_minutes BETWEEN 1 AND 1440', name='training_learning_reported_minutes'),
        CheckConstraint("status IN ('pending','confirmed','rejected')", name='training_learning_record_status'),
        CheckConstraint(
            "(status = 'confirmed' AND effective_minutes IS NOT NULL AND effective_minutes BETWEEN 1 AND reported_minutes) OR "
            "(status IN ('pending','rejected') AND effective_minutes IS NULL)",
            name='training_learning_effective_minutes',
        ),
        CheckConstraint(
            "(status = 'pending' AND reviewed_at IS NULL AND reviewed_by IS NULL) OR "
            "(status <> 'pending' AND reviewed_at IS NOT NULL AND reviewed_by IS NOT NULL)",
            name='training_learning_review_identity',
        ),
        Index('ix_training_learning_records', 'assignment_id', 'study_on'),
        Index(
            'uq_training_learning_one_day', 'assignment_id', 'study_on', unique=True,
            postgresql_where=text("status IN ('pending','confirmed')"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    assignment_id: Mapped[int] = mapped_column(ForeignKey('training_learning_assignment.id', ondelete='RESTRICT'))
    study_on: Mapped[date] = mapped_column(Date)
    reported_minutes: Mapped[int] = mapped_column(Integer)
    detail: Mapped[str] = mapped_column(Text)
    submitted_by: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'))
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    status: Mapped[str] = mapped_column(String(16), server_default='pending')
    effective_minutes: Mapped[int | None] = mapped_column(Integer)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'))
    review_note: Mapped[str | None] = mapped_column(Text)


class TrainingCheckIn(Base):
    __tablename__ = 'training_check_in'
    __table_args__ = (
        CheckConstraint("source IN ('employee','administrator')", name='training_check_in_source'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    enrollment_id: Mapped[int] = mapped_column(
        ForeignKey('training_enrollment.id', ondelete='RESTRICT'), unique=True,
    )
    source: Mapped[str] = mapped_column(String(16))
    attendance_on: Mapped[date] = mapped_column(Date)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    recorded_by: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'))
    note: Mapped[str | None] = mapped_column(Text)


class TrainingCertificate(Base):
    __tablename__ = 'training_certificate'

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    enrollment_id: Mapped[int] = mapped_column(
        ForeignKey('training_enrollment.id', ondelete='RESTRICT'), unique=True,
    )
    certificate_no: Mapped[str] = mapped_column(String(40), unique=True)
    training_title: Mapped[str] = mapped_column(String(128))
    employee_name: Mapped[str] = mapped_column(String(128))
    effective_minutes: Mapped[int] = mapped_column(Integer)
    triggering_user_id: Mapped[int | None] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'))
    issued_from: Mapped[str] = mapped_column(String(32))
    issue_conditions: Mapped[dict] = mapped_column(JSON)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TrainingCourseResource(Base):
    __tablename__ = 'training_course_resource'
    __table_args__ = (CheckConstraint(
        '(url IS NOT NULL AND filename IS NULL AND file_sha256 IS NULL AND file_content IS NULL) OR '
        '(url IS NULL AND filename IS NOT NULL AND file_sha256 IS NOT NULL AND file_content IS NOT NULL)',
        name='training_resource_kind',
    ),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    course_id: Mapped[int] = mapped_column(ForeignKey('training_course.id', ondelete='CASCADE'), index=True)
    title: Mapped[str] = mapped_column(String(128))
    url: Mapped[str | None] = mapped_column(String(2048))
    filename: Mapped[str | None] = mapped_column(String(255))
    file_sha256: Mapped[str | None] = mapped_column(String(64))
    file_content: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
