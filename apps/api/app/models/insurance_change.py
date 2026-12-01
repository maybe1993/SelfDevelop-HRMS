"""HR 按指定月份办理社保、公积金。每次办理保留一份记录。"""
from datetime import datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, Numeric, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class InsuranceMonthlyChange(Base):
    __tablename__ = 'insurance_monthly_change'
    __table_args__ = (
        UniqueConstraint('employee_id', 'request_id', name='uq_ins_month_emp_request'),
        Index('ix_ins_month_emp_period', 'employee_id', 'effective_month', 'id'),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey('employee.id', ondelete='RESTRICT'))
    effective_month: Mapped[str] = mapped_column(String(7))
    request_id: Mapped[str] = mapped_column(String(36))
    reason: Mapped[str] = mapped_column(String(500))
    actor_id: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class InsuranceMonthlyComponent(Base):
    __tablename__ = 'insurance_monthly_component'
    __table_args__ = (
        CheckConstraint("component IN ('si','hf')", name='component_kind'),
        CheckConstraint("(status='active' AND policy_id IS NOT NULL AND declared_base>0 AND declared_base IS NOT NULL) "
                        "OR (status='stopped' AND policy_id IS NULL AND declared_base IS NULL)", name='component_terms'),
    )
    change_id: Mapped[int] = mapped_column(ForeignKey('insurance_monthly_change.id', ondelete='RESTRICT'), primary_key=True)
    component: Mapped[str] = mapped_column(String(2), primary_key=True)
    status: Mapped[str] = mapped_column(String(8))
    policy_id: Mapped[int | None] = mapped_column(ForeignKey('si_policy.id', ondelete='RESTRICT'))
    declared_base: Mapped[Decimal | None] = mapped_column(Numeric(14,2))
