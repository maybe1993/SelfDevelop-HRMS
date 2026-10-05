"""W3 人事管理：人事档案、合同、生命周期事件。

设计要点：
- LifecycleEvent 记录**每一次**状态变化，不覆盖历史。
  员工档案被反复改写后无法回答"当时是什么状态"，
  而薪资、社保、审计都要追溯历史。
- Contract 独立成表并带解除标记：到期预警不能对已解除合同误报。
- PersonnelProfile 承载档案扩展字段，与 Employee 主表分离，
  避免常用列表查询被大字段拖慢。
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class Position(Base, TimestampMixin):
    """岗位（职级体系）。"""

    __tablename__ = "position"
    __table_args__ = (
        UniqueConstraint("code", name="uq_position_code"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    # 职级：1 最低。用于薪资带宽与晋升判断
    level: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    sequence: Mapped[str | None] = mapped_column(String(32), nullable=True, comment="职系")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active", server_default="active")


class PersonnelProfile(Base, TimestampMixin):
    """人事档案扩展信息。

    与 Employee 分离：列表页不需要证件号等敏感字段。
    证件类字段由字段权限控制（INV-043），无权者看不到而非看到掩码。
    """

    __tablename__ = "personnel_profile"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="CASCADE"), nullable=False, unique=True
    )

    id_card: Mapped[str | None] = mapped_column(String(32), nullable=True)
    gender: Mapped[str | None] = mapped_column(String(8), nullable=True)
    birth_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    email: Mapped[str | None] = mapped_column(String(128), nullable=True)
    address: Mapped[str | None] = mapped_column(Text, nullable=True)

    emergency_contact: Mapped[str | None] = mapped_column(String(64), nullable=True)
    emergency_phone: Mapped[str | None] = mapped_column(String(32), nullable=True)

    # 入职前档案：前雇主、备注
    previous_employer: Mapped[str | None] = mapped_column(String(128), nullable=True)
    remark: Mapped[str | None] = mapped_column(Text, nullable=True)


class Contract(Base, TimestampMixin):
    """劳动合同。

    end_date 为空表示无固定期限（不应产生到期预警）。
    """

    __tablename__ = "contract"
    __table_args__ = (
        Index("ix_contract_end_date", "end_date"),
        Index("ix_contract_employee", "employee_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="CASCADE"), nullable=False
    )
    contract_no: Mapped[str] = mapped_column(String(64), nullable=False)

    contract_type: Mapped[str] = mapped_column(
        String(24), nullable=False, default="fixed_term", server_default="fixed_term",
        comment="fixed_term固定期限/open_ended无固定期限",
    )
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    # 续签次数：用于「连续续签三次应转为无固定期限」等合规判断
    renewal_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")

    terminated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    terminated_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    file_url: Mapped[str | None] = mapped_column(String(255), nullable=True)
    remark: Mapped[str | None] = mapped_column(Text, nullable=True)


class LifecycleEvent(Base, TimestampMixin):
    """生命周期事件流水（只增不改）。

    记录每次入职/转正/调动/离职，供审计与历史追溯。
    不做覆盖是有意的：INV-008 要求可追溯。
    """

    __tablename__ = "lifecycle_event"
    __table_args__ = (
        Index("ix_lifecycle_event_employee", "employee_id"),
        Index("ix_lifecycle_event_date", "effective_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="CASCADE"), nullable=False
    )

    # hire/confirm/transfer/rehire/resign
    action: Mapped[str] = mapped_column(String(24), nullable=False)
    status_before: Mapped[str | None] = mapped_column(String(16), nullable=True)
    status_after: Mapped[str] = mapped_column(String(16), nullable=False)

    effective_date: Mapped[date] = mapped_column(Date, nullable=False)

    department_before: Mapped[int | None] = mapped_column(Integer, nullable=True)
    department_after: Mapped[int | None] = mapped_column(Integer, nullable=True)
    position_before: Mapped[int | None] = mapped_column(Integer, nullable=True)
    position_after: Mapped[int | None] = mapped_column(Integer, nullable=True)

    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    operated_by: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # 关联审批实例，便于回溯是哪次审批通过的
    approval_instance_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class TransferRecord(Base, TimestampMixin):
    """调动记录（保留独立表便于 HR 单独查询调岗历史）。"""

    __tablename__ = "transfer_record"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="CASCADE"), nullable=False
    )

    effective_date: Mapped[date] = mapped_column(Date, nullable=False)
    department_before: Mapped[int | None] = mapped_column(Integer, nullable=True)
    department_after: Mapped[int | None] = mapped_column(Integer, nullable=True)
    position_before: Mapped[int | None] = mapped_column(Integer, nullable=True)
    position_after: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # 调岗原因分类，便于统计
    transfer_type: Mapped[str] = mapped_column(
        String(24), nullable=False, default="transfer", server_default="transfer",
        comment="transfer平调/promotion晋升/demotion降职/transfer_out借调",
    )
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    operated_by: Mapped[int | None] = mapped_column(Integer, nullable=True)


class SalaryProfile(Base, TimestampMixin):
    """员工薪资档案（年薪逐人配置）。

    W5 计算基础。这里只存**配置**，不存计算结果——
    计算结果在 payroll_result 中且带快照。
    """

    __tablename__ = "salary_profile"
    __table_args__ = (
        Index("ix_salary_profile_employee", "employee_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="CASCADE"), nullable=False
    )

    effective_from: Mapped[date] = mapped_column(Date, nullable=False)

    # 月薪 / 年薪（金额一律 Numeric，禁用 float：INV-005）
    monthly_salary: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    annual_salary: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)

    # 年薪发放方式：monthly 全额月发 / bimonthly 50%月+50%年底 / quarterly 季发
    annual_payout_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default="monthly", server_default="monthly"
    )
    monthly_payout_ratio: Mapped[Decimal] = mapped_column(
        Numeric(5, 4), nullable=False, default=Decimal("1.0"), server_default="1.0",
        comment="年薪按月发放的比例，其余在年底发放",
    )

    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="CNY", server_default="CNY")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active", server_default="active")
    remark: Mapped[str | None] = mapped_column(Text, nullable=True)
