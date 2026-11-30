"""逐人年度发放计划；每次保存新记录，旧计划保留。"""
from datetime import datetime
from decimal import Decimal
from sqlalchemy import DateTime, ForeignKey, Integer, JSON, Numeric, String, Text, UniqueConstraint, CheckConstraint, func
from sqlalchemy.orm import Mapped, mapped_column
from app.models.base import Base


class AnnualPaymentPlan(Base):
    __tablename__ = 'payroll_annual_plan'
    __table_args__ = (
        UniqueConstraint('employee_id', 'year', 'version', name='uq_annual_employee_year_version'),
        CheckConstraint('year BETWEEN 1900 AND 9998', name='ck_annual_plan_year'),
        CheckConstraint('version > 0', name='ck_annual_plan_version'),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False)
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    month_ratios: Mapped[list] = mapped_column(JSON, nullable=False)
    salary_profiles: Mapped[list] = mapped_column(JSON, nullable=False)
    opening_balance: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False)
    digest: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class AnnualPayrollRecord(Base):
    __tablename__ = 'payroll_annual_record'
    __table_args__ = (
        UniqueConstraint('employee_id', 'period', name='uq_annual_record_employee_period'),
        UniqueConstraint('detail_id', name='uq_annual_record_detail'),
        CheckConstraint('concentrated_amount >= 0 AND incurred_deductions >= 0 AND applied_deductions >= 0 AND carry_balance >= 0', name='ck_annual_record_nonnegative'),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False)
    period: Mapped[str] = mapped_column(String(7), nullable=False)
    detail_id: Mapped[int] = mapped_column(ForeignKey('payroll_detail.id', ondelete='RESTRICT'), nullable=False)
    concentrated_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    incurred_deductions: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    applied_deductions: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    carry_balance: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    basis: Mapped[dict] = mapped_column(JSON, nullable=False)
    digest: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
