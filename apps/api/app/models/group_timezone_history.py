"""按员工和生效排班日保留当时明确确认的时区及人员范围。"""
from datetime import date, datetime

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, JSON, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class AttendanceGroupTimezoneHistory(Base):
    __tablename__ = 'attendance_group_timezone_history'
    __table_args__ = (
        UniqueConstraint('employee_id', 'effective_date', name='uq_attendance_group_timezone_employee_date'),
        CheckConstraint("length(trim(timezone)) > 0", name='attendance_group_timezone_not_blank'),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False)
    group_id: Mapped[int] = mapped_column(ForeignKey('attendance_group.id', ondelete='RESTRICT'), nullable=False)
    group_name: Mapped[str] = mapped_column(String(64), nullable=False)
    timezone: Mapped[str] = mapped_column(String(32), nullable=False)
    effective_date: Mapped[date] = mapped_column(Date, nullable=False)
    scope_snapshot: Mapped[dict] = mapped_column(JSON(none_as_null=True), nullable=False)
    created_by: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
