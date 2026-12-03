"""借调保留员工原部门，另存日期范围及工资分段的核对资料。"""
from datetime import date, datetime

from sqlalchemy import JSON, CheckConstraint, Date, DateTime, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class EmployeeSecondment(Base, TimestampMixin):
    __tablename__ = 'employee_secondment'
    __table_args__ = (
        CheckConstraint('end_date >= start_date', name='ck_secondment_date_order'),
        CheckConstraint('home_department_id != host_department_id', name='ck_secondment_distinct_departments'),
        Index('ix_secondment_employee_dates', 'employee_id', 'start_date', 'end_date'),
        Index('ix_secondment_host_dates', 'host_department_id', 'start_date', 'end_date'),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey('employee.id', ondelete='RESTRICT'))
    home_department_id: Mapped[int] = mapped_column(ForeignKey('department.id', ondelete='RESTRICT'))
    host_department_id: Mapped[int] = mapped_column(ForeignKey('department.id', ondelete='RESTRICT'))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    reason: Mapped[str] = mapped_column(String(300))
    created_by: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'))
    cancelled_by: Mapped[int | None] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_reason: Mapped[str | None] = mapped_column(String(300))


class SecondmentPayrollAllocation(Base, TimestampMixin):
    __tablename__ = 'secondment_payroll_allocation'

    id: Mapped[int] = mapped_column(primary_key=True)
    payroll_detail_id: Mapped[int] = mapped_column(ForeignKey('payroll_detail.id', ondelete='CASCADE'), unique=True)
    basis_digest: Mapped[str] = mapped_column(String(64))
    allocations: Mapped[dict] = mapped_column(JSON)
    reason: Mapped[str] = mapped_column(String(300))
    recorded_by: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'))
