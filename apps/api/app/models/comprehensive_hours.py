"""确认后的综合工时决定及各项实际去向。"""
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, JSON, Numeric, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class ComprehensiveHoursSettlement(Base):
    __tablename__ = 'comprehensive_hours_settlement'
    __table_args__ = (
        UniqueConstraint('employee_id', 'start_date', 'end_date', name='uq_comprehensive_hours_employee_period'),
        CheckConstraint("end_date >= start_date AND action IN ('carry','settle')", name='comprehensive_hours_period_action'),
        CheckConstraint('salary_minutes >= 0 AND comp_credit_minutes >= 0 AND comp_debit_minutes >= 0',
                        name='comprehensive_hours_nonnegative_usage'),
        CheckConstraint('(salary_minutes = 0 AND salary_month IS NULL) OR (salary_minutes > 0 AND salary_month IS NOT NULL)',
                        name='comprehensive_hours_salary_target'),
        Index('ix_comprehensive_hours_salary_month_employee', 'salary_month', 'employee_id'),
        Index('ix_comprehensive_hours_comp_quota', 'comp_quota_id'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    rule_id: Mapped[int] = mapped_column(ForeignKey('comprehensive_hours_rule.id', ondelete='RESTRICT'))
    employee_id: Mapped[int] = mapped_column(ForeignKey('employee.id', ondelete='RESTRICT'))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    action: Mapped[str] = mapped_column(String(12))
    reason: Mapped[str] = mapped_column(String(300))
    source_digest: Mapped[str] = mapped_column(String(64))
    sources: Mapped[dict] = mapped_column(JSON)
    carry_source_id: Mapped[int | None] = mapped_column(
        ForeignKey('comprehensive_hours_settlement.id', ondelete='RESTRICT'), unique=True)
    carry_in_minutes: Mapped[int] = mapped_column(Integer)
    carry_out_minutes: Mapped[int] = mapped_column(Integer)
    settlement_balance_minutes: Mapped[int] = mapped_column(Integer)
    salary_minutes: Mapped[int] = mapped_column(Integer)
    salary_month: Mapped[str | None] = mapped_column(String(7))
    salary_detail_id: Mapped[int | None] = mapped_column(ForeignKey('payroll_detail.id', ondelete='RESTRICT'))
    comp_type: Mapped[str | None] = mapped_column(String(24))
    comp_quota_id: Mapped[int | None] = mapped_column(ForeignKey('leave_quota.id', ondelete='RESTRICT'))
    comp_credit_minutes: Mapped[int] = mapped_column(Integer)
    comp_debit_minutes: Mapped[Decimal] = mapped_column(Numeric(16, 2))
    comp_expires_on: Mapped[date | None] = mapped_column(Date)
    comp_allocations: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    actor_id: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'))
    confirmed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
