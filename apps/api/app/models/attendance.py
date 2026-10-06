"""W4 考勤数据模型：打卡记录 + 导入批次。

对应 docs/design/attendance-and-import-api.md。

设计要点：
- PunchRecord 以 (source_system, external_id) 唯一 → 数据库层兜底幂等，
  即使应用层判断被绕过也不会产生重复数据。
- content_hash 用于区分「完全重复」与「同键不同内容」。
- ImportBatch 记录每一批的原始行、结果与错误，便于对账与追溯。
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin


class PunchRecord(Base, TimestampMixin):
    """一条打卡记录（来自外部系统或手工补录）。"""

    __tablename__ = "punch_record"
    __table_args__ = (
        # 幂等的最后一道防线：同一外部系统的同一记录标识只能有一行
        UniqueConstraint("source_system", "external_id", name="uq_punch_record_source_external"),
        Index("ix_punch_record_emp_date", "employee_id", "work_date"),
        Index("ix_punch_record_date", "work_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="CASCADE"), nullable=False
    )
    work_date: Mapped[date] = mapped_column(Date, nullable=False)

    # 上班/下班
    punch_type: Mapped[str] = mapped_column(String(16), nullable=False, default="punch_in")

    # 相对当日 00:00 的分钟数；>1440 表示跨日（次日）
    punch_minute: Mapped[int] = mapped_column(Integer, nullable=False)

    source_system: Mapped[str] = mapped_column(String(32), nullable=False, default="manual")
    external_id: Mapped[str] = mapped_column(String(128), nullable=False)

    # 内容指纹：区分"完全重复"（跳过）与"同键不同内容"（拒绝）
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)

    import_batch_id: Mapped[int | None] = mapped_column(
        ForeignKey("attendance_import_batch.id", ondelete="SET NULL"), nullable=True
    )

    # 手工修正过的记录：对账时不得被外部数据覆盖（INV-015）
    manually_corrected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    remark: Mapped[str | None] = mapped_column(Text, nullable=True)


class AttendanceImportBatch(Base, TimestampMixin):
    """一次导入批次的结果记录，用于对账与追溯。"""

    __tablename__ = "attendance_import_batch"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    batch_no: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    source_system: Mapped[str] = mapped_column(String(32), nullable=False)
    client_batch_no: Mapped[str | None] = mapped_column(String(120), nullable=True)
    mapping_version: Mapped[str] = mapped_column(String(32), nullable=False, default="v1")

    work_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    status: Mapped[str] = mapped_column(String(16), nullable=False, default="success")
    total_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    success_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duplicate_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # 错误明细 JSON，便于前端直接展示与后续重分析
    errors: Mapped[str | None] = mapped_column(Text, nullable=True)

    submitted_by: Mapped[int | None] = mapped_column(
        ForeignKey("employee.id", ondelete="SET NULL"), nullable=True
    )

    records: Mapped[list[PunchRecord]] = relationship(
        "PunchRecord", back_populates=None, lazy="noload"
    )


class DailyAttendance(Base, TimestampMixin):
    """日考勤汇总（由打卡记录 + 排班 + 假别计算得出）。

    单独落表而不是每次实时算：算薪必须基于**快照**，
    否则事后修改排班会改写历史工资的依据（INV-008）。
    """

    __tablename__ = "daily_attendance"
    __table_args__ = (
        UniqueConstraint("employee_id", "work_date", name="uq_daily_attendance_emp_date"),
        Index("ix_daily_attendance_date", "work_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="CASCADE"), nullable=False
    )
    work_date: Mapped[date] = mapped_column(Date, nullable=False)

    shift_id: Mapped[int | None] = mapped_column(
        ForeignKey("attendance_shift.id", ondelete="SET NULL"), nullable=True
    )

    standard_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    actual_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # 加班三分（INV-003）：工作日/休息日/法定节假日独立统计
    workday_ot_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    restday_ot_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    holiday_ot_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    late_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    early_leave_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    is_absent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_missing_punch: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # 异常标记，逗号分隔（如 late,early_leave,missing_punch）
    exceptions: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # 计算依据的快照信息，保证历史可复现
    leave_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rule_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    calculated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class AttendanceShift(Base, TimestampMixin):
    """班次定义（可配置，不硬编码）。"""

    __tablename__ = "attendance_shift"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)

    # 班次时段：start_minute/end_minute 相对 00:00 的分钟数
    start_minute: Mapped[int] = mapped_column(Integer, nullable=False)
    end_minute: Mapped[int] = mapped_column(Integer, nullable=False)
    # 跨日班次 end < start 时归属开始日（INV-005）
    crosses_midnight: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # 休息时段（不进标准工时），可为空
    break_start_minute: Mapped[int | None] = mapped_column(Integer, nullable=True)
    break_end_minute: Mapped[int | None] = mapped_column(Integer, nullable=True)

    standard_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=480)

    # 迟到/早退容忍（分钟）
    late_tolerance_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    early_tolerance_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    remark: Mapped[str | None] = mapped_column(Text, nullable=True)


class AttendanceRule(Base, TimestampMixin):
    """考勤规则参数（HR 可配置，带生效日期与版本）。"""

    __tablename__ = "attendance_rule"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    version: Mapped[str] = mapped_column(String(16), nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)

    # 加班倍率（可配置，非硬编码 INV-003）
    workday_ot_rate: Mapped[Decimal] = mapped_column(
        Numeric(6, 3), nullable=False, default=Decimal("1.5")
    )
    restday_ot_rate: Mapped[Decimal] = mapped_column(
        Numeric(6, 3), nullable=False, default=Decimal("2.0")
    )
    holiday_ot_rate: Mapped[Decimal] = mapped_column(
        Numeric(6, 3), nullable=False, default=Decimal("3.0")
    )

    # 折算口径（可配置，默认 21.75 天 / 8 小时）
    standard_workdays: Mapped[Decimal] = mapped_column(
        Numeric(6, 2), nullable=False, default=Decimal("21.75")
    )
    daily_work_hours: Mapped[Decimal] = mapped_column(
        Numeric(6, 2), nullable=False, default=Decimal("8.00")
    )

    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
