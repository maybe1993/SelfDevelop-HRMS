"""审批采用的调薪档案，以及沿用原安排的年度计划。"""
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, JSON, Numeric, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class SalaryAdjustApprovalEffect(Base):
    __tablename__ = 'salary_adjust_approval_effect'
    __table_args__ = (CheckConstraint("salary_kind IN ('monthly','annual')", name='salary_kind'),
                      CheckConstraint('new_amount >= 0', name='nonnegative_amount'))

    instance_id: Mapped[int] = mapped_column(ForeignKey('flow_instance.id', ondelete='RESTRICT'), primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False)
    approved_by: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False)
    source_profile_id: Mapped[int] = mapped_column(ForeignKey('salary_profile.id', ondelete='RESTRICT'), nullable=False)
    profile_id: Mapped[int] = mapped_column(ForeignKey('salary_profile.id', ondelete='RESTRICT'), unique=True, nullable=False)
    source_signature: Mapped[str] = mapped_column(String(64), nullable=False)
    effective_date: Mapped[date] = mapped_column(Date, nullable=False)
    salary_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    new_amount: Mapped[Decimal] = mapped_column(Numeric(14,2), nullable=False)
    annual_plan_versions: Mapped[list] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
