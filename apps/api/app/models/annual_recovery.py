"""年度多发款的核定及后续收回历史；旧工资和原税费不改写。"""
from datetime import datetime
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, JSON, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column
from app.models.base import Base


class AnnualRecoveryRegistration(Base):
    __tablename__ = 'payroll_annual_recovery'
    __table_args__ = (
        UniqueConstraint('employee_id', 'version', name='uq_annual_recovery_version'),
        UniqueConstraint('employee_id', 'request_key', name='uq_annual_recovery_request'),
        CheckConstraint('version > 0', name='ck_annual_recovery_version'),
        CheckConstraint('year BETWEEN 1900 AND 9998', name='ck_annual_recovery_year'),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False)
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    request_key: Mapped[str] = mapped_column(String(128), nullable=False)
    source_id: Mapped[str] = mapped_column(String(128), nullable=False)
    registration: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_by: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False)
    digest: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class AnnualRecoveryEvent(Base):
    __tablename__ = 'payroll_annual_recovery_event'
    __table_args__ = (
        UniqueConstraint('registration_id', 'version', name='uq_annual_recovery_event_version'),
        UniqueConstraint('employee_id', 'request_key', name='uq_annual_recovery_event_request'),
        UniqueConstraint('employee_id', 'receipt_key', name='uq_annual_recovery_event_receipt'),
        CheckConstraint('version > 0', name='ck_annual_recovery_event_version'),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False)
    registration_id: Mapped[int] = mapped_column(ForeignKey('payroll_annual_recovery.id', ondelete='RESTRICT'), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    request_key: Mapped[str] = mapped_column(String(128), nullable=False)
    receipt_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    event: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_by: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False)
    digest: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
