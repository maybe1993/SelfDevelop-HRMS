"""按员工及排班日登记打卡宽限规则，保留启用和停用的操作依据。"""
from datetime import date, datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class AttendancePunchTolerance(Base):
    __tablename__ = 'attendance_punch_tolerance'
    __table_args__ = (
        CheckConstraint("length(trim(name)) > 0", name='name_not_blank'),
        CheckConstraint("end_date - start_date BETWEEN 0 AND 365", name='date_range'),
        CheckConstraint("late_tolerance BETWEEN 0 AND 1440", name='late_tolerance_range'),
        CheckConstraint("early_tolerance BETWEEN 0 AND 1440", name='early_tolerance_range'),
        CheckConstraint("status IN ('draft', 'active', 'inactive')", name='valid_status'),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    start_date: Mapped[date]
    end_date: Mapped[date]
    late_tolerance: Mapped[int]
    early_tolerance: Mapped[int]
    status: Mapped[str] = mapped_column(String(8), server_default='draft')
    created_by: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    activated_by: Mapped[int | None] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'))
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    activation_reason: Mapped[str | None] = mapped_column(String(300))
    deactivated_by: Mapped[int | None] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'))
    deactivated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deactivation_reason: Mapped[str | None] = mapped_column(String(300))
    employees: Mapped[list['AttendancePunchToleranceEmployee']] = relationship(
        order_by='AttendancePunchToleranceEmployee.employee_id', lazy='raise',
    )


class AttendancePunchToleranceEmployee(Base):
    __tablename__ = 'attendance_punch_tolerance_employee'

    rule_id: Mapped[int] = mapped_column(
        ForeignKey('attendance_punch_tolerance.id', ondelete='RESTRICT'), primary_key=True,
    )
    employee_id: Mapped[int] = mapped_column(
        ForeignKey('employee.id', ondelete='RESTRICT'), primary_key=True, index=True,
    )
