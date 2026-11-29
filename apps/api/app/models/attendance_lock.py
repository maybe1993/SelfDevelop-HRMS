"""明确员工和日期的考勤锁定及只追加操作记录。"""
from datetime import date
from sqlalchemy import Date, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column
from app.models.base import Base, TimestampMixin


class AttendanceLock(Base, TimestampMixin):
    __tablename__ = 'attendance_lock'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    employee_ids: Mapped[list] = mapped_column(JSON)
    created_by: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(Text)


class AttendanceLockEvent(Base, TimestampMixin):
    __tablename__ = 'attendance_lock_event'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    lock_id: Mapped[int] = mapped_column(ForeignKey('attendance_lock.id', ondelete='RESTRICT'))
    action: Mapped[str] = mapped_column(String(16))
    actor_id: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(Text)
    closing_basis: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
