"""日报每次核定的调休转入及差额，历史记录保留。"""
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, JSON, Numeric, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class OvertimeLeaveCredit(Base):
    __tablename__ = 'overtime_leave_credit'
    __table_args__ = (
        CheckConstraint('credited_minutes >= 0', name='credited_nonnegative'),
        Index('ix_ot_leave_credit_employee_date', 'employee_id', 'work_date', 'id'),
        Index('uq_ot_leave_credit_first', 'employee_id', 'work_date', unique=True,
              postgresql_where=text('previous_id IS NULL')),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey('employee.id', ondelete='RESTRICT'))
    work_date: Mapped[date] = mapped_column(Date)
    expires_on: Mapped[date | None] = mapped_column(Date)
    previous_id: Mapped[int | None] = mapped_column(ForeignKey('overtime_leave_credit.id', ondelete='RESTRICT'), unique=True)
    quota_id: Mapped[int] = mapped_column(ForeignKey('leave_quota.id', ondelete='RESTRICT'), index=True)
    credited_minutes: Mapped[Decimal] = mapped_column(Numeric(16, 2))
    change_minutes: Mapped[Decimal] = mapped_column(Numeric(16, 2))
    overtime_basis: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    actor_id: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
