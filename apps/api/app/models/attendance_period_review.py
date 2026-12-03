"""员工周期确认的摘要版本、本人回复及经办决定。"""
from datetime import date

from sqlalchemy import CheckConstraint, Date, ForeignKey, Integer, JSON, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class AttendancePeriodReview(Base, TimestampMixin):
    __tablename__ = 'attendance_period_review'
    __table_args__ = (
        UniqueConstraint('employee_id', 'start_date', 'end_date', name='uq_period_review_employee_dates'),
        CheckConstraint('end_date >= start_date', name='period_review_dates'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey('employee.id', ondelete='RESTRICT'))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)


class AttendancePeriodRevision(Base, TimestampMixin):
    __tablename__ = 'attendance_period_revision'
    __table_args__ = (UniqueConstraint('actor_id', 'request_id', name='uq_period_revision_request'),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    review_id: Mapped[int] = mapped_column(ForeignKey('attendance_period_review.id', ondelete='RESTRICT'), index=True)
    deadline: Mapped[date] = mapped_column(Date)
    summary: Mapped[dict] = mapped_column(JSON)
    source_digest: Mapped[str] = mapped_column(String(64))
    request_id: Mapped[str] = mapped_column(String(36))
    previous_id: Mapped[int | None] = mapped_column(ForeignKey('attendance_period_revision.id', ondelete='RESTRICT'), unique=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'))
    reason: Mapped[str] = mapped_column(String(300))


class AttendancePeriodResponse(Base, TimestampMixin):
    __tablename__ = 'attendance_period_response'
    __table_args__ = (CheckConstraint("action IN ('confirmed','feedback')", name='period_response_action'),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    revision_id: Mapped[int] = mapped_column(ForeignKey('attendance_period_revision.id', ondelete='RESTRICT'), unique=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'))
    action: Mapped[str] = mapped_column(String(12))
    comment: Mapped[str | None] = mapped_column(String(500))


class AttendancePeriodDecision(Base, TimestampMixin):
    __tablename__ = 'attendance_period_decision'
    __table_args__ = (
        CheckConstraint("action IN ('lock','keep')", name='period_decision_action'),
        CheckConstraint("(action = 'lock' AND lock_id IS NOT NULL) OR (action = 'keep' AND lock_id IS NULL)",
                        name='period_decision_lock_link'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    revision_id: Mapped[int] = mapped_column(ForeignKey('attendance_period_revision.id', ondelete='RESTRICT'), unique=True)
    response_id: Mapped[int | None] = mapped_column(ForeignKey('attendance_period_response.id', ondelete='RESTRICT'))
    actor_id: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'))
    action: Mapped[str] = mapped_column(String(12))
    reason: Mapped[str] = mapped_column(String(300))
    lock_id: Mapped[int | None] = mapped_column(ForeignKey('attendance_lock.id', ondelete='RESTRICT'))
    reused_lock: Mapped[bool]
