"""工资个税参数和员工核对资料，只追加版本。"""
from datetime import date
from sqlalchemy import Date, ForeignKey, Integer, JSON, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from app.models.base import Base, TimestampMixin


class PayrollTaxPolicy(Base, TimestampMixin):
    __tablename__ = 'payroll_tax_policy'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    parameters: Mapped[dict] = mapped_column(JSON, nullable=False)
    source: Mapped[str] = mapped_column(String(500), nullable=False)
    created_by: Mapped[int] = mapped_column(Integer, nullable=False)


class PayrollTaxInput(Base, TimestampMixin):
    __tablename__ = 'payroll_tax_input'
    __table_args__ = (UniqueConstraint('employee_id','period','version',name='uq_payroll_tax_input_version'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey('employee.id',ondelete='RESTRICT'), nullable=False)
    period: Mapped[str] = mapped_column(String(7), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    policy_id: Mapped[int] = mapped_column(ForeignKey('payroll_tax_policy.id',ondelete='RESTRICT'), nullable=False)
    parameters: Mapped[dict] = mapped_column(JSON, nullable=False)
    reason: Mapped[str] = mapped_column(String(500), nullable=False)
    created_by: Mapped[int] = mapped_column(Integer, nullable=False)
