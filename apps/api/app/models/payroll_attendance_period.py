from datetime import date

from sqlalchemy import Boolean, CheckConstraint, Date, ForeignKey, Index, Integer, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class PayrollAttendancePeriod(Base, TimestampMixin):
    """员工本期工资采用的考勤起止日期，重新指定时留存之前的版本。"""
    __tablename__ = 'payroll_attendance_period'
    __table_args__ = (
        CheckConstraint('start_date <= end_date', name='payroll_period_dates'),
        Index('uq_payroll_period_current', 'employee_id', 'pay_month', unique=True,
              postgresql_where=text('active')),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey('employee.id', ondelete='RESTRICT'))
    pay_month: Mapped[str] = mapped_column(String(7))
    period_id: Mapped[int] = mapped_column(Integer)
    period_name: Mapped[str] = mapped_column(String(64))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    actor_id: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'))
    active: Mapped[bool] = mapped_column(Boolean, server_default=text('true'), default=True)
