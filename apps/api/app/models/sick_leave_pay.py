"""病假工资的员工核定和地区规则。每次更正保存新版本。"""
from datetime import date
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, ForeignKey, Integer, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class SickLeavePayAssessment(Base, TimestampMixin):
    __tablename__ = 'sick_leave_pay_assessment'
    __table_args__ = (
        UniqueConstraint('employee_id', 'effective_from', 'version'),
        CheckConstraint('version > 0', name='version'),
        CheckConstraint('service_months >= 0 AND monthly_base >= 0', name='values'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey('employee.id', ondelete='RESTRICT'))
    effective_from: Mapped[date] = mapped_column(Date)
    version: Mapped[int] = mapped_column(Integer)
    service_months: Mapped[int] = mapped_column(Integer)
    monthly_base: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    source: Mapped[str] = mapped_column(String(500))
    reason: Mapped[str] = mapped_column(String(500))
    created_by: Mapped[int] = mapped_column(Integer)


class SickLeavePayRule(Base, TimestampMixin):
    __tablename__ = 'sick_leave_pay_rule'
    __table_args__ = (
        UniqueConstraint('policy_code', 'effective_from', 'version'),
        CheckConstraint('version > 0', name='version'),
        CheckConstraint("duration_mode IN ('continuous', 'calendar_year', 'none')", name='duration_mode'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # SiPolicy.code 在同地区的各生效版本间保持一致，以它关联地区。
    policy_code: Mapped[str] = mapped_column(String(32))
    effective_from: Mapped[date] = mapped_column(Date)
    version: Mapped[int] = mapped_column(Integer)
    duration_mode: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str] = mapped_column(String(500))
    created_by: Mapped[int] = mapped_column(Integer)


class SickLeavePayBand(Base):
    __tablename__ = 'sick_leave_pay_band'
    __table_args__ = (
        UniqueConstraint('rule_id', 'service_from_months', 'duration_from_days'),
        CheckConstraint('service_from_months >= 0 AND (service_to_months IS NULL OR '
                        'service_to_months > service_from_months)', name='service_range'),
        CheckConstraint('duration_from_days >= 0 AND (duration_to_days IS NULL OR '
                        'duration_to_days > duration_from_days)', name='duration_range'),
        CheckConstraint('pay_ratio >= 0', name='pay_ratio'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    rule_id: Mapped[int] = mapped_column(ForeignKey('sick_leave_pay_rule.id', ondelete='RESTRICT'))
    service_from_months: Mapped[int] = mapped_column(Integer)
    service_to_months: Mapped[int | None] = mapped_column(Integer)
    duration_from_days: Mapped[Decimal] = mapped_column(Numeric(12, 6))
    duration_to_days: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    pay_ratio: Mapped[Decimal] = mapped_column(Numeric(12, 6))
