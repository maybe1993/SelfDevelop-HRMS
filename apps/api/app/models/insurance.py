"""W6 社保福利模型。

设计要点（对应 docs/design/payroll-engine.md §7）：
- 政策（si_policy + si_policy_rate）是**生效日期化的规则主数据**，
  计算路径不硬编码任何比例/上下限。
- 员工参保（employee_insurance）指向政策，带申报基数；
  同一员工时间区间不得重叠（一段时期只参一个地方）。
- 计算引擎 payroll_insurance.compute_insurance 是纯函数，
  本模块负责把 DB 行装配成它需要的 InsurancePolicy。
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint, func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin

RATE = Numeric(8, 6)
MONEY = Numeric(18, 4)


class SiPolicy(Base, TimestampMixin):
    """参保地政策（某地某日生效的一组费率）。"""

    __tablename__ = "si_policy"
    __table_args__ = (
        UniqueConstraint("code", "effective_from", name="uq_si_policy_code_eff"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="active", server_default="active"
    )
    remark: Mapped[str | None] = mapped_column(Text, nullable=True)


class SiPolicyRate(Base, TimestampMixin):
    """政策下单个险种的费率与基数上下限。"""

    __tablename__ = "si_policy_rate"
    __table_args__ = (
        UniqueConstraint("policy_id", "kind", name="uq_si_rate_policy_kind"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    policy_id: Mapped[int] = mapped_column(
        ForeignKey("si_policy.id", ondelete="CASCADE"), nullable=False
    )
    # pension/medical/unemployment/work_injury/maternity/housing
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    employee_rate: Mapped[Decimal] = mapped_column(RATE, nullable=False)
    employer_rate: Mapped[Decimal] = mapped_column(RATE, nullable=False)
    base_floor: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    base_ceiling: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    remark: Mapped[str | None] = mapped_column(Text, nullable=True)


class EmployeeInsurance(Base, TimestampMixin):
    """员工参保方案（生效区间制：[effective_from, effective_to)）。

    effective_to 为空表示当前有效。算薪时按期间命中：
    区间未覆盖算薪月份 → 明确报错阻断（P6，不猜不填）。
    """

    __tablename__ = "employee_insurance"
    __table_args__ = (
        Index("ix_employee_insurance_emp", "employee_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="CASCADE"), nullable=False
    )
    policy_id: Mapped[int] = mapped_column(
        ForeignKey("si_policy.id", ondelete="RESTRICT"), nullable=False
    )
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    declared_base: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    # 基数所属年度（年度调基审计用）
    base_year: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="active", server_default="active"
    )
    remark: Mapped[str | None] = mapped_column(Text, nullable=True)


class SupplementalCoverage(Base):
    __tablename__ = 'supplemental_coverage'
    __table_args__ = (
        UniqueConstraint('employee_id', 'request_id', name='uq_supplemental_coverage_request'),
        CheckConstraint('end_date >= start_date', name='supplemental_coverage_dates'),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey('employee.id', ondelete='RESTRICT'))
    kind: Mapped[str] = mapped_column(String(100))
    insurer: Mapped[str] = mapped_column(String(150))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    request_id: Mapped[str] = mapped_column(String(36))
    recorded_by: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
