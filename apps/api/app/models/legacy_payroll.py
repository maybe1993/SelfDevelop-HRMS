"""外部原工资身份和不可覆盖的核对版本；不表示本系统已锁定工资。"""
from datetime import datetime
from decimal import Decimal
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, JSON, Numeric, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column
from app.models.base import Base


class LegacyPayrollEmployee(Base):
    __tablename__ = 'legacy_payroll_employee'
    __table_args__ = (UniqueConstraint('source_system', 'employee_key', name='uq_lp_employee_identity'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_system: Mapped[str] = mapped_column(String(128), nullable=False)
    employee_key: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class LegacyPayrollEmployeeVersion(Base):
    __tablename__ = 'legacy_payroll_employee_version'
    __table_args__ = (
        UniqueConstraint('mapping_id', 'version', name='uq_lp_employee_version'),
        UniqueConstraint('request_key', name='uq_lp_employee_request'),
        CheckConstraint('version > 0', name='ck_lp_employee_version'),
        Index('ix_lp_employee_version_employee', 'employee_id', 'mapping_id'),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    mapping_id: Mapped[int] = mapped_column(ForeignKey('legacy_payroll_employee.id', ondelete='RESTRICT'), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    employee_id: Mapped[int] = mapped_column(ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False)
    mapping_reference: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    request_key: Mapped[str] = mapped_column(String(128), nullable=False)
    previous_digest: Mapped[str | None] = mapped_column(String(64), nullable=True)
    digest: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class LegacyPayrollWage(Base):
    __tablename__ = 'legacy_payroll_wage'
    __table_args__ = (
        UniqueConstraint('mapping_id', 'wage_key', name='uq_lp_wage_identity'),
        UniqueConstraint('canonical_key', name='uq_lp_wage_canonical'),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    mapping_id: Mapped[int] = mapped_column(ForeignKey('legacy_payroll_employee.id', ondelete='RESTRICT'), nullable=False)
    wage_key: Mapped[str] = mapped_column(String(128), nullable=False)
    original_identity: Mapped[dict] = mapped_column(JSON, nullable=False)
    canonical_key: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class LegacyPayrollWageVersion(Base):
    __tablename__ = 'legacy_payroll_wage_version'
    __table_args__ = (
        UniqueConstraint('wage_id', 'version', name='uq_lp_wage_version'),
        UniqueConstraint('request_key', name='uq_lp_wage_request'),
        CheckConstraint('version > 0', name='ck_lp_wage_version'),
        CheckConstraint('gross_income >= 0 AND net_paid >= 0 AND annual_income >= 0 '
            'AND income_tax >= 0 AND si_employee >= 0 AND hf_employee >= 0', name='ck_lp_wage_nonnegative'),
        Index('ix_lp_wage_version_employee_period', 'employee_id', 'period'),
        Index('ix_lp_wage_version_document', 'document_key'),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    wage_id: Mapped[int] = mapped_column(ForeignKey('legacy_payroll_wage.id', ondelete='RESTRICT'), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    employee_id: Mapped[int] = mapped_column(ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False)
    mapping_version_id: Mapped[int] = mapped_column(ForeignKey('legacy_payroll_employee_version.id', ondelete='RESTRICT'), nullable=False)
    period: Mapped[str] = mapped_column(String(7), nullable=False)
    document_key: Mapped[str] = mapped_column(String(64), nullable=False)
    gross_income: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    net_paid: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    annual_income: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    income_tax: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    si_employee: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    hf_employee: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    snapshot: Mapped[dict] = mapped_column(JSON, nullable=False)
    request_key: Mapped[str] = mapped_column(String(128), nullable=False)
    previous_digest: Mapped[str | None] = mapped_column(String(64), nullable=True)
    digest: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
