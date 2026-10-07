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

    # W11 班次升级：多班段 / 弹性 / 不定时 / 休班次
    shift_kind: Mapped[str] = mapped_column(
        String(16), nullable=False, default="fixed", server_default="fixed",
        comment="fixed固定/flexible弹性（宽放内到岗即算）/free不定时（不计迟到早退）/rest休",
    )
    flexible_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0",
        comment="弹性宽放分钟数（flexible 班次专用）",
    )
    segments_json: Mapped[str | None] = mapped_column(
        Text, nullable=True,
        comment='多班段 [{"start":"HH:MM","end":"HH:MM","kind":"work|rest",'
                '"punch":"required|optional"}]；空 = 沿用旧单段模型',
    )
    # W13 反馈①：上下班时间的归属日（0=当天 1=后一天 -1=前一天）
    start_day_offset: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0",
        comment="上班时间归属日：0当天/1后一天/-1前一天",
    )
    end_day_offset: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0",
        comment="下班时间归属日：0当天/1后一天/-1前一天",
    )

    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    remark: Mapped[str | None] = mapped_column(Text, nullable=True)


class ShiftSchedule(Base, TimestampMixin):
    """排班计划：员工 × 日期 → 班次。

    制造业场景的核心表：
    - 同一员工同一天只有一条排班（唯一约束），改班即覆盖
    - source 记录排班来源：manual 手工 / cycle 倒班循环 / import 导入
    - 无排班的日期由重算逻辑按"做几休几默认规则"或休息日处理
    """

    __tablename__ = "shift_schedule"
    __table_args__ = (
        UniqueConstraint("employee_id", "work_date", name="uq_shift_schedule_emp_date"),
        Index("ix_shift_schedule_date", "work_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="CASCADE"), nullable=False
    )
    work_date: Mapped[date] = mapped_column(Date, nullable=False)
    shift_id: Mapped[int] = mapped_column(
        ForeignKey("attendance_shift.id", ondelete="CASCADE"), nullable=False
    )
    source: Mapped[str] = mapped_column(
        String(16), nullable=False, default="manual", server_default="manual",
        comment="manual/cycle/import",
    )


class HolidayCalendar(Base, TimestampMixin):
    """法定节假日 + 调休补班日（按国务院年度安排，HR 可维护）。

    kind=holiday  当日为假日（休息，出勤计 3 倍加班）
    kind=workday  当日为调休补班日（上班，即使落在周末也算工作日）
    重算考勤时据此判定 day_type，不再单纯按周末推断。
    """

    __tablename__ = "holiday_calendar"
    __table_args__ = (Index("ix_holiday_calendar_year", "year"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    holiday_date: Mapped[date] = mapped_column(Date, nullable=False, unique=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    year: Mapped[int] = mapped_column(Integer, nullable=False)


class LeaveRecord(Base, TimestampMixin):
    """请假记录（假别/时段/审批状态）。

    与考勤联动的唯一权威来源：重算日考勤时，取当日"已批准"的请假
    折算 leave_minutes 扣减出勤，请假当天无打卡不算旷工。
    status=pending/rejected 不参与考勤计算。
    """

    __tablename__ = "leave_record"
    __table_args__ = (
        Index("ix_leave_record_emp", "employee_id"),
        Index("ix_leave_record_date", "start_date", "end_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="CASCADE"), nullable=False
    )
    leave_type: Mapped[str] = mapped_column(String(16), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    # 当日时段（分钟，相对 00:00），支持半天假：上午 0-720 / 下午 720-1440
    start_minute: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    end_minute: Mapped[int] = mapped_column(Integer, nullable=False, default=1440, server_default="1440")
    leave_days: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False, default=Decimal("1"), server_default="1")
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    approval_instance_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pending", server_default="pending",
        comment="pending/approved/rejected/cancelled",
    )


class LeaveType(Base, TimestampMixin):
    """假期类型配置（W11）：假别可由 HR 自定义。

    预置 8 类（病/事/年/婚/产/陪产/丧/工伤），可新增/停用；
    leave_record.leave_type 引用本表 key。
    """

    __tablename__ = "leave_type"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(24), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(32), nullable=False)
    paid: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    unit: Mapped[str] = mapped_column(String(8), nullable=False, default="day", server_default="day")
    annual_quota: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    quota_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default="none", server_default="none",
        comment="none不限额/annual按自然年发放/onboard入职发放",
    )
    allow_half_day: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    # W12 假期规则（用户反馈⑪：每类假期有各自的可设定规则）
    gender_limit: Mapped[str] = mapped_column(
        String(8), nullable=False, default="none", server_default="none",
        comment="none不限/male限男性/female限女性",
    )
    min_unit: Mapped[str] = mapped_column(
        String(8), nullable=False, default="day", server_default="day",
        comment="最小请假单位：day整天/half半天/hour小时",
    )
    max_continuous_days: Mapped[Decimal] = mapped_column(
        Numeric(6, 2), nullable=False, default=Decimal("0"), server_default="0",
        comment="单次连续请假上限天数，0=不限",
    )
    advance_notice_days: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0",
        comment="需提前申请的天数，0=不限制",
    )
    require_proof: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
        comment="是否需要证明材料",
    )
    # W13 反馈③④⑤⑥：额度计算方式 / 调休 / 公休
    quota_calc_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default="none", server_default="none",
        comment="none无额度/fixed固定额度/tenure按司龄计算",
    )
    annual_tenure_rules: Mapped[str | None] = mapped_column(
        Text, nullable=True,
        comment='司龄分档 JSON [{"years":1,"days":5},...]，tenure 模式使用',
    )
    special_kind: Mapped[str] = mapped_column(
        String(16), nullable=False, default="normal", server_default="normal",
        comment="normal普通/compensatory调休（额度来自加班）",
    )
    ot_type_scope: Mapped[str | None] = mapped_column(
        String(16), nullable=True,
        comment="调休可抵扣的加班类型：all/workday/restday/holiday",
    )
    ot_to_leave_ratio: Mapped[Decimal] = mapped_column(
        Numeric(6, 2), nullable=False, default=Decimal("1"), server_default="1",
        comment="加班时长→调休时长比例",
    )
    expiry_months: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0",
        comment="额度有效期（月），0=不过期",
    )
    is_public_rest: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
        comment="公休：额度随排班休息日，不参与请假扣薪",
    )
    remark: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active", server_default="active")


class AttendanceSpecial(Base, TimestampMixin):
    """考勤专项记录（W12 用户反馈⑫：打卡之外的考勤事件分开记录）。

    special_type 区分：overtime 加班 / business_trip 出差 / outing 外出 /
    compensatory 调休。与打卡记录（punch_record）和请假（leave_record）
    互补，日报详情页聚合展示。
    """

    __tablename__ = "attendance_special"
    __table_args__ = (
        Index("ix_attendance_special_emp", "employee_id"),
        Index("ix_attendance_special_date", "start_date", "end_date"),
        Index("ix_attendance_special_type", "special_type"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="CASCADE"), nullable=False
    )
    special_type: Mapped[str] = mapped_column(String(16), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    start_minute: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    end_minute: Mapped[int] = mapped_column(Integer, nullable=False, default=1440, server_default="1440")
    hours: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    destination: Mapped[str | None] = mapped_column(String(128), nullable=True)
    approval_instance_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="approved", server_default="approved",
        comment="pending/approved/rejected/cancelled",
    )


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


class OvertimeRule(Base, TimestampMixin):
    """加班规则（W13 反馈⑨：多场景加班规则管理，与调休联动）。

    每条规则描述一个加班场景：工作日延时/休息日加班/法定节假日加班，
    起算与取整、计酬方式（加班费/转调休/两者）、倍率与调休换算比例。
    """

    __tablename__ = "overtime_rule"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    rule_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="workday",
        comment="workday工作日/restday休息日/holiday法定节假日",
    )
    min_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False, default=30, server_default="30",
        comment="加班起算分钟数",
    )
    round_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False, default=30, server_default="30",
        comment="取整粒度（分钟），向下取整",
    )
    pay_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default="ot_pay", server_default="ot_pay",
        comment="ot_pay加班费/compensatory转调休/both两者",
    )
    # W14 反馈④：每人每月加班时长上限（分钟），0=不限
    max_minutes_per_month: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0",
        comment="每人每月加班时长上限（分钟），0=不限",
    )
    ratio: Mapped[Decimal] = mapped_column(
        Numeric(6, 3), nullable=False, default=Decimal("1.5"), server_default="1.5",
        comment="加班费倍率",
    )
    compensatory_ratio: Mapped[Decimal] = mapped_column(
        Numeric(6, 2), nullable=False, default=Decimal("1"), server_default="1",
        comment="转调休比例（时长换算）",
    )
    need_approval: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true",
        comment="是否需审批",
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active", server_default="active")
    remark: Mapped[str | None] = mapped_column(Text, nullable=True)


class AttendanceMonthSummary(Base, TimestampMixin):
    """考勤月报汇总（W13 反馈⑩：员工 × 月份快照，报表查询不重复聚合日表）。"""

    __tablename__ = "attendance_month_summary"
    __table_args__ = (
        UniqueConstraint("employee_id", "period", name="uq_att_month_emp_period"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="CASCADE"), nullable=False
    )
    period: Mapped[str] = mapped_column(String(7), nullable=False, comment="YYYY-MM")

    should_come_days: Mapped[Decimal] = mapped_column(
        Numeric(5, 1), nullable=False, default=Decimal("0"), server_default="0",
        comment="应出勤天数",
    )
    actual_days: Mapped[Decimal] = mapped_column(
        Numeric(5, 1), nullable=False, default=Decimal("0"), server_default="0",
        comment="实际出勤天数",
    )
    workday_ot_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    restday_ot_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    holiday_ot_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    late_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    early_leave_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    absent_days: Mapped[Decimal] = mapped_column(
        Numeric(5, 1), nullable=False, default=Decimal("0"), server_default="0",
        comment="旷工天数",
    )
    missing_punch_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    leave_days_by_type: Mapped[str | None] = mapped_column(
        Text, nullable=True, comment='按假别请假天数字典 JSON {"annual":1.5,...}'
    )
    calculated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class LeaveQuota(Base, TimestampMixin):
    """假期额度账本（W13 反馈④⑤⑩：员工 × 假类 × 年度 额度发放与占用）。"""

    __tablename__ = "leave_quota"
    __table_args__ = (
        UniqueConstraint("employee_id", "leave_type", "year", name="uq_leave_quota_emp_type_year"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="CASCADE"), nullable=False
    )
    leave_type: Mapped[str] = mapped_column(String(24), nullable=False)
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    granted_days: Mapped[Decimal] = mapped_column(
        Numeric(6, 2), nullable=False, default=Decimal("0"), server_default="0",
        comment="发放额度（天）",
    )
    used_days: Mapped[Decimal] = mapped_column(
        Numeric(6, 2), nullable=False, default=Decimal("0"), server_default="0",
        comment="已使用（天）",
    )
    source: Mapped[str] = mapped_column(
        String(16), nullable=False, default="manual", server_default="manual",
        comment="manual手工/fixed固定/tenure司龄计算/overtime加班转入",
    )
    remark: Mapped[str | None] = mapped_column(Text, nullable=True)
