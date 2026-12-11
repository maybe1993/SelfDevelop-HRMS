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
    Boolean, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, JSON,
    UniqueConstraint, CheckConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin


class PunchRecord(Base, TimestampMixin):
    """一条打卡记录（来自外部系统或手工补录）。"""

    __tablename__ = "punch_record"

    makeup_revocation: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    replacement_punch_id: Mapped[int | None] = mapped_column(ForeignKey('punch_record.id'), nullable=True)

    @classmethod
    def effective(cls):
        return cls.makeup_revocation.is_(None) & cls.replacement_punch_id.is_(None)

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

    # 有实际报送时刻的记录保留原始依据。历史日期和分钟不回填为瞬间。
    occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    source_time_raw: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_time_policy_id: Mapped[int | None] = mapped_column(
        ForeignKey('punch_source_time_version.id', ondelete='RESTRICT'), nullable=True)
    group_timezone_history_id: Mapped[int | None] = mapped_column(
        ForeignKey('attendance_group_timezone_history.id', ondelete='RESTRICT'), nullable=True)
    source_utc_offset_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    local_timezone: Mapped[str | None] = mapped_column(String(64), nullable=True)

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
    authenticated_device: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default='false')
    request_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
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

    basis_event_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    input_signature: Mapped[str | None] = mapped_column(String(64), nullable=True)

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
    actual_late_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    actual_early_leave_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)

    is_absent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_missing_punch: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # 异常标记，逗号分隔（如 late,early_leave,missing_punch）
    exceptions: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # 计算依据的快照信息，保证历史可复现
    leave_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rule_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    outing_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    outing_basis: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    exempt_result: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    exempt_basis: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    public_result: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    public_basis: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    closing_result: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    closing_basis: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    trip_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    trip_basis: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    overtime_basis: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    normal_time_basis: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    punch_selection_basis: Mapped[list[dict] | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    day_ownership_basis: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    calculated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class AttendanceChange(Base, TimestampMixin):
    """每次已生效请假或加班变化的影响范围；同员工与重算共用锁。"""
    __tablename__ = 'attendance_change'
    __table_args__ = (CheckConstraint('(leave_record_id IS NOT NULL AND special_record_id IS NULL) OR (leave_record_id IS NULL AND special_record_id IS NOT NULL)', name='source_exactly_one'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey('employee.id', ondelete='CASCADE'), nullable=False, index=True)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    leave_record_id: Mapped[int | None] = mapped_column(ForeignKey('leave_record.id', ondelete='RESTRICT'), nullable=True)
    special_record_id: Mapped[int | None] = mapped_column(ForeignKey('attendance_special.id', ondelete='RESTRICT'), nullable=True)
    reason: Mapped[str] = mapped_column(String(200), nullable=False)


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
    punch_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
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
    leave_type: Mapped[str] = mapped_column(String(24), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    # 当日时段（分钟，相对 00:00），支持半天假：上午 0-720 / 下午 720-1440
    start_minute: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    end_minute: Mapped[int] = mapped_column(Integer, nullable=False, default=1440, server_default="1440")
    leave_days: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False, default=Decimal("1"), server_default="1")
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
    comp_expiry_mode: Mapped[str | None] = mapped_column(String(20))
    comp_expiry_month: Mapped[int | None] = mapped_column(Integer)
    comp_expiry_anchor_year: Mapped[int | None] = mapped_column(Integer)
    balance_unit: Mapped[str | None] = mapped_column(String(8))
    balance_step: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    allow_overdraft: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    overdraft_limit: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False, default=Decimal(0), server_default="0")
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
    # W15 休假规则（复刻 iHR360 休假规则文档）
    count_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default="workday", server_default="workday",
        comment="请假时长计算 workday按工作日/natural_day按自然日",
    )
    min_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0",
        comment="最小请假时长（分钟），0=不限",
    )
    step_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0",
        comment="请假步长（分钟），0=不限",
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
    # ---- W15 加班规则 v2（复刻 iHR360 加班规则文档） ----
    scope_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="department", server_default="department",
        comment="适用范围类型：employee/position/department（优先级 人员>职位>部门）",
    )
    scope_values: Mapped[str] = mapped_column(
        Text, nullable=True,
        comment="适用范围值 JSON 数组（部门/职位/员工 id 列表）；旧空值需核对，不自动扩为全部",
    )
    judge_mode: Mapped[str] = mapped_column(
        String(32), nullable=False, default="approval_only", server_default="approval_only",
        comment="时长判定：approval_only审批时长/approval_n_punch_intersection交集/"
                "approval_n_punch_min最小值/punch_only实际打卡",
    )
    punch_window_start_min: Mapped[int] = mapped_column(
        Integer, nullable=False, default=60, server_default="60",
        comment="加班开始取卡范围（分钟）",
    )
    punch_window_end_min: Mapped[int] = mapped_column(
        Integer, nullable=False, default=60, server_default="60",
        comment="加班结束取卡范围（分钟）",
    )
    overlap_punch_required: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
        comment="重叠时段打卡：与班段取卡范围重叠时是否要求重复打卡",
    )
    step_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False, default=30, server_default="30",
        comment="加班步长（分钟），有效时长向下圆整到步长倍数",
    )
    max_minutes_per_day: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0",
        comment="单日最大有效时长（分钟），0=不限",
    )
    belong_mode: Mapped[str] = mapped_column(
        String(24), nullable=False, default="natural_split", server_default="natural_split",
        comment="加班时长归属日：start_day/end_day/natural_split/"
                "nearest_shift/nearest_workday_shift/workday_first",
    )
    fixed_belong_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default="schedule_day", server_default="schedule_day",
        comment="固定加班归属日：natural_split自然日拆分/schedule_day排班日",
    )
    type_judge: Mapped[str] = mapped_column(
        String(20), nullable=False, default="self", server_default="self",
        comment="加班类型判定：self员工自主/schedule_calendar排班日历/work_calendar工作日历",
    )
    carry_mode: Mapped[str] = mapped_column(
        String(20), nullable=False, default="belong_date", server_default="belong_date",
        comment="结转时间：update_date/belong_date/effective_date/apply_start_date",
    )
    min_apply_hours: Mapped[Decimal] = mapped_column(
        Numeric(6, 2), nullable=False, default=Decimal("0"), server_default="0",
        comment="限制申请时长 ≥ X 小时，0=不限",
    )
    apply_in_advance_days: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0",
        comment="发起时间至少提前 N 天，0=不限",
    )
    apply_max_defer_days: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0",
        comment="至多可补请 M 天前的加班，0=不限",
    )
    max_minutes_per_week: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0",
        comment="每人每周加班时长上限（分钟），0=不限",
    )
    show_month_accumulate: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
        comment="加班申请单上显示当月加班时长",
    )
    rest_deduct_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default="none", server_default="none",
        comment="休息扣除方式：self_decide员工自主/none不扣除/direct直接扣除",
    )
    rest_when: Mapped[str] = mapped_column(
        String(12), nullable=False, default="on_calc", server_default="on_calc",
        comment="何时扣除：on_submit申请时/on_calc系统计算有效时长时",
    )
    rest_deduct_scope: Mapped[str] = mapped_column(
        String(16), nullable=False, default="shift_segment", server_default="shift_segment",
        comment="扣除设置：shift_segment班段内/fixed_segment固定时间段/fixed_amount按固定时长",
    )
    rest_fixed_segments: Mapped[str] = mapped_column(
        Text, nullable=True,
        comment='固定时间段 JSON [["HH:MM","HH:MM"],...]，fixed_segment 用',
    )
    rest_reduce_full_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0",
        comment="满减：每次满 X 分钟（0=不用满减）",
    )
    rest_reduce_deduct_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0",
        comment="满减：扣除 Y 分钟（须 ≤ X）",
    )
    business_trip_punch_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default="system_overlap", server_default="system_overlap",
        comment="公出加班取卡：system_overlap/self_choose/rest_as_punch",
    )
    effective_date: Mapped[date | None] = mapped_column(
        Date, nullable=True,
        comment="规则生效日期（不可早于 3 个月前）",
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
    exempt_summary: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    public_summary: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    input_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)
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
        Numeric(12, 6), nullable=False, default=Decimal("0"), server_default="0",
        comment="发放额度（天）",
    )
    used_days: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), nullable=False, default=Decimal("0"), server_default="0",
        comment="已使用（天）",
    )
    reserved_days: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False, default=Decimal('0'), server_default='0')
    source: Mapped[str] = mapped_column(
        String(16), nullable=False, default="manual", server_default="manual",
        comment="manual手工/fixed固定/tenure司龄计算/overtime加班转入",
    )
    remark: Mapped[str | None] = mapped_column(Text, nullable=True)


class LeaveUsage(Base, TimestampMixin):
    """每张新申请的额度预占/使用凭据；历史资料不自动迁入。"""
    __tablename__ = 'leave_usage'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instance_id: Mapped[int | None] = mapped_column(ForeignKey('flow_instance.id', ondelete='RESTRICT'), unique=True)
    leave_record_id: Mapped[int | None] = mapped_column(ForeignKey('leave_record.id', ondelete='RESTRICT'), unique=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False, index=True)
    leave_type: Mapped[str] = mapped_column(String(24), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    calculation: Mapped[dict] = mapped_column(JSON, nullable=False)


class LeaveQuotaReview(Base, TimestampMixin):
    """每次人工核对仅追加，保留当时的旧单、原账、结果和依据。"""
    __tablename__ = 'leave_quota_review'
    __table_args__ = (UniqueConstraint('quota_id', 'preview_token', name='uq_quota_review_preview'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    quota_id: Mapped[int] = mapped_column(ForeignKey('leave_quota.id', ondelete='RESTRICT'), nullable=False, index=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False)
    historical_days: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False)
    history_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    preview_token: Mapped[str] = mapped_column(String(64), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[dict] = mapped_column(JSON, nullable=False)


class WorkCalendar(Base, TimestampMixin):
    """工作日历（W15 复刻 iHR360《工作日历》文档）。

    按周休息（做五休二）/按月休息（每月 1、8、15、22）/无固定休息（轮班）；
    遇法定节假日自动排休；特殊日期可把某天工作日↔休息日对调。
    """

    __tablename__ = "work_calendar"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    rest_kind: Mapped[str] = mapped_column(
        String(16), nullable=False, default="weekly", server_default="weekly",
        comment="weekly按周/monthly按月/none无固定休息",
    )
    rest_weekdays: Mapped[str | None] = mapped_column(
        String(16), nullable=True, comment="按周休息日 '5,6'（0=周一）",
    )
    rest_month_days: Mapped[str | None] = mapped_column(
        String(64), nullable=True, comment="按月休息日 '1,8,15,22'",
    )
    sync_legal_holiday: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true",
        comment="遇法定节假日自动排休",
    )
    rest_shift_id: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="休班次（排休自动排成该班次）",
    )
    holiday_region: Mapped[str | None] = mapped_column(
        String(32), nullable=True, comment="同步国家节假日地区，如 中国大陆",
    )
    special_dates: Mapped[str | None] = mapped_column(
        Text, nullable=True,
        comment='特殊日期 JSON [{"date":"2026-05-01","to_rest":true}]',
    )
    is_default: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
    )


class AttendanceGroup(Base, TimestampMixin):
    """排班分组（W15 复刻 iHR360《排班分组》文档）。

    出勤时间和空间条件类似的员工统一排班；引用工作日历+班次+打卡方式，
    可指定排班专员；适用范围优先级与加班规则一致（人员>职位>部门）。
    """

    __tablename__ = "attendance_group"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    calendar_id: Mapped[int | None] = mapped_column(
        ForeignKey("work_calendar.id", ondelete="SET NULL"), nullable=True,
    )
    shift_ids: Mapped[str | None] = mapped_column(
        Text, nullable=True, comment="可用班次 JSON 数组，空=全部",
    )
    default_shift_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    auto_default_shift_id: Mapped[int | None] = mapped_column(
        Integer, nullable=True,
        comment="默认自动排班班次（近30天排得最多，不满足则取默认班次）",
    )
    employee_can_choose_shift: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
        comment="员工是否可选择班次",
    )
    multi_shift_per_day: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
        comment="一天可多班次",
    )
    photo_required: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
        comment="拍照打卡",
    )
    outside_policy: Mapped[str] = mapped_column(
        String(16), nullable=False, default="outing", server_default="outing",
        comment="地点半径外打卡：outing外勤打卡/forbid禁止打卡/approve需审批",
    )
    outside_photo: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
        comment="半径外打卡需现场拍照",
    )
    outside_face: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
        comment="半径外打卡需人脸识别",
    )
    timezone: Mapped[str] = mapped_column(
        String(32), nullable=False, default="UTC+8", server_default="UTC+8",
        comment="时区设置",
    )
    punch_method_ids: Mapped[str | None] = mapped_column(
        Text, nullable=True, comment="打卡方式 JSON 数组",
    )
    specialist_user_id: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="排班专员（空=HR 排班）",
    )
    scope_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="department", server_default="department",
    )
    scope_relation: Mapped[str] = mapped_column(
        String(4), nullable=False, default="or", server_default="or",
        comment="适用范围关系 or或/and且",
    )
    position_ids: Mapped[str | None] = mapped_column(
        Text, nullable=True, comment="适用职位 JSON 数组",
    )
    scope_values: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="active", server_default="active",
    )


class PunchMethod(Base, TimestampMixin):
    """打卡方式（W15 复刻 iHR360《打卡方式》文档）。

    地点/WiFi/考勤机/自主签到四类，可并行使用。
    """

    __tablename__ = "punch_method"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    kind: Mapped[str] = mapped_column(
        String(16), nullable=False,
        comment="location地点/wifi/机器考勤机/self自主签到",
    )
    latitude: Mapped[Decimal | None] = mapped_column(Numeric(10, 6), nullable=True)
    longitude: Mapped[Decimal | None] = mapped_column(Numeric(10, 6), nullable=True)
    radius_meters: Mapped[int | None] = mapped_column(Integer, nullable=True)
    wifi_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    wifi_mac: Mapped[str | None] = mapped_column(String(32), nullable=True)
    wifi_entries: Mapped[str | None] = mapped_column(
        Text, nullable=True,
        comment='WiFi条目 JSON [{"name":"办公WiFi","mac":"AA:BB:CC:DD:EE:FF"}]（一方案多 WiFi）',
    )
    photo_required: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
        comment="拍照打卡",
    )
    is_default: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true",
    )


class MakeupRule(Base, TimestampMixin):
    """补卡规则（W15 复刻 iHR360《补卡规则》文档）。

    多规则；适用范围优先级 员工>职位>职级>部门>员工类型；
    默认规则兜底不可删；次数限制按月/按天；单据后补时间限制。
    """

    __tablename__ = "makeup_rule"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    is_default: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
        comment="默认规则（兜底，不可删）",
    )
    allow_punch_correction: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default='false')
    allow_both_punches: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
    )
    allow_makeup: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true",
    )
    require_reason: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
    )
    reasons: Mapped[str | None] = mapped_column(
        Text, nullable=True, comment='可选补卡原因 JSON ["忘打卡",...]',
    )
    belong_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default="schedule_day", server_default="schedule_day",
        comment="补卡归属 schedule_day排班日/natural_day自然日",
    )
    monthly_limit: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0", comment="每月次数上限，0=不限",
    )
    daily_limit: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0", comment="每日次数上限，0=不限",
    )
    defer_days_limit: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0",
        comment="仅允许补 N 天内的卡，0=不限",
    )
    work_time_only: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
        comment="仅允许补工作时间内的卡",
    )
    monthly_limit_start_day: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="每月次数从 N 号起算（空=1号）",
    )
    allowed_types: Mapped[str | None] = mapped_column(
        String(64), nullable=True, comment="允许补卡类型，逗号分隔：缺卡/迟到/早退；空=不限",
    )
    deadline_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default="natural_days", server_default="natural_days",
        comment="补卡时限：natural_days过去N自然日/current_month当前考勤月/next_month_n_day次月N日前",
    )
    next_month_deadline_day: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="deadline_mode=next_month_n_day 时的 N 日",
    )
    hint_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default="none", server_default="none",
        comment="补卡申请提示：none不展示/recent_days展示当天及以前N天/whole_month考勤月",
    )
    hint_recent_days: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="hint_mode=recent_days 的 N 天",
    )
    scope_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="department", server_default="department",
    )
    scope_values: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="active", server_default="active",
    )


class AttendancePeriod(Base, TimestampMixin):
    """考勤周期（W15 复刻 iHR360《考勤周期》文档）。

    多周期（默认周期=自然月 1 号至月底）；月报手动/自动锁定；
    员工确认；锁定后限制申请单据类型；适用范围不可重叠。
    """

    __tablename__ = "attendance_period"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    start_day: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1",
        comment="周期开始日（1-31）",
    )
    end_day: Mapped[int] = mapped_column(
        Integer, nullable=False, default=31, server_default="31",
        comment="周期结束日；跨月时 >31 表示次月 (end_day-31) 号",
    )
    cross_month: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
    )
    lock_mode: Mapped[str] = mapped_column(
        String(8), nullable=False, default="manual", server_default="manual",
        comment="manual手动锁定/auto自动锁定",
    )
    auto_lock_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    require_confirm: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
        comment="月报需员工确认",
    )
    lock_restrict: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
        comment="锁定后限制申请单据",
    )
    locked_types: Mapped[str | None] = mapped_column(
        String(128), nullable=True, comment="锁定后禁止申请的单据类型，逗号分隔",
    )
    scope_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="all", server_default="all",
        comment="all全体/department/position/employee_type",
    )
    scope_values: Mapped[str | None] = mapped_column(Text, nullable=True)
    exclude_employee_ids: Mapped[str | None] = mapped_column(
        Text, nullable=True, comment="排除员工 JSON 数组（适用范围之外再排除）",
    )
    pending_doc_action: Mapped[str] = mapped_column(
        String(8), nullable=False, default="keep", server_default="keep",
        comment="锁定后进行中单据：void作废/keep不处理",
    )
    notify_employee: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
        comment="锁定月报是否给员工发送通知",
    )
    locked: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
        comment="当前周期是否已锁定（运行态）",
    )
    is_default: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
        comment="默认周期（仅一个）",
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="active", server_default="active",
    )


class ExceptionAlertRule(Base, TimestampMixin):
    """考勤异常提醒规则（W15 复刻 iHR360《异常提醒设置》文档）。

    对象：员工本人/直属领导/部门负责人/排班专员；
    周期：按日/按周/按月；范围：本周/上周/上一工作日/本月/上月。
    """

    __tablename__ = "exception_alert_rule"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    target: Mapped[str] = mapped_column(
        String(16), nullable=False,
        comment="employee/mgr_leader/dept_leader/schedule_specialist",
    )
    alert_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="attendance", server_default="attendance",
        comment="提醒类型：attendance出勤异常/missed_punch漏卡/schedule_forget排班遗忘",
    )
    alert_time: Mapped[str | None] = mapped_column(
        String(8), nullable=True, comment="提醒时间点 HH:MM（空=当天考勤完成后）",
    )
    cycle: Mapped[str] = mapped_column(
        String(8), nullable=False, default="week", server_default="week",
        comment="day/week/month",
    )
    weekdays: Mapped[str | None] = mapped_column(
        String(16), nullable=True, comment="按周提醒日 '1,3,5'",
    )
    month_day: Mapped[int | None] = mapped_column(Integer, nullable=True)
    scope: Mapped[str] = mapped_column(
        String(16), nullable=False, default="this_week", server_default="this_week",
        comment="this_week/last_week/last_workday/this_month/last_month",
    )
    channels: Mapped[str] = mapped_column(
        String(64), nullable=False, default="app", server_default="app",
        comment="提醒方式 app/email",
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true",
    )


class ScheduleCompliance(Base, TimestampMixin):
    """排班合规规则（W15 复刻 iHR360《排班合规》文档）。

    排班修改窗口（仅可编辑上月/本月/N 天后/每月 N 号后）；
    每周/每考勤周期排班工时预警；加班合规值控制。
    """

    __tablename__ = "schedule_compliance"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    edit_window: Mapped[str] = mapped_column(
        String(24), nullable=False, default="this_month", server_default="this_month",
        comment="last_month/this_month/next_n_days/day_of_month",
    )
    edit_window_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    weekly_warn_hours: Mapped[Decimal | None] = mapped_column(Numeric(5, 1), nullable=True)
    period_warn_hours: Mapped[Decimal | None] = mapped_column(Numeric(6, 1), nullable=True)
    ot_block_hours: Mapped[Decimal | None] = mapped_column(
        Numeric(6, 1), nullable=True,
        comment="周期加班+加班申请超过 X 小时禁止排班",
    )
    notify_employee: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
    )
    notify_specialist: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
    )
    no_overlap_consecutive_days: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
        comment="连续两天班次时间不可重叠（至少大于1分钟）",
    )
    rest_day_no_rest_shift: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
        comment="万年历休息日不可排休息班次",
    )
    holiday_no_rest_shift: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
        comment="万年历法定节假日不可排休息班次",
    )
    ot_day_rest_only: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
        comment="有归属时间在当天的加班申请的当天只能排休",
    )
    approval_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
        comment="排班审批开启",
    )
    scope_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="all", server_default="all",
    )
    scope_values: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="active", server_default="active",
    )


class AttendanceExempt(Base, TimestampMixin):
    """考勤豁免（W15 复刻 iHR360《考勤规则》文档）：

    员工/部门不参与考勤——无需打卡，不统计迟到早退缺勤。
    """

    __tablename__ = "attendance_exempt"
    __table_args__ = (
        UniqueConstraint("target_type", "target_id", name="uq_att_exempt_target"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    target_type: Mapped[str] = mapped_column(
        String(16), nullable=False, comment="employee/department",
    )
    target_id: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    no_punch_display: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true",
        comment="考勤豁免人员不展示打卡记录",
    )


class ComprehensiveHoursRule(Base, TimestampMixin):
    """综合工时制规则（W18 对标 iHR360《综合工时》文档）。

    周期（月1/2/3/6/12）+ 周期标准工时（固定/按排班）+ 生效月；
    超时结转（当前周期/上周期/前N周期结算；全部转薪资/全部转调休/限额拆分）；
    不足工时（不处理/挂账/调休抵扣/透支）；节假日工时归属。
    """

    __tablename__ = "comprehensive_hours_rule"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    scope_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="position", server_default="position",
        comment="position职位/employee员工（仅综合工时制的对象）",
    )
    scope_values: Mapped[str | None] = mapped_column(Text, nullable=True)
    scope_relation: Mapped[str] = mapped_column(
        String(4), nullable=False, default="or", server_default="or",
        comment="适用范围关系 or/and",
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="active", server_default="active",
    )
    cycle_months: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1",
        comment="综合工时周期（月）：1/2/3/6/12",
    )
    standard_hours_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default="fixed", server_default="fixed",
        comment="周期标准工时：fixed固定/shift按排班",
    )
    standard_hours: Mapped[Decimal | None] = mapped_column(
        Numeric(7, 1), nullable=True, comment="固定标准工时（小时）",
    )
    effective_month: Mapped[str | None] = mapped_column(
        String(7), nullable=True, comment="生效月 YYYY-MM",
    )
    prorate_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default="natural_day", server_default="natural_day",
        comment="入离职/调转折算：natural_day按自然日",
    )
    settle_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default="current", server_default="current",
        comment="转薪资结算周期：current当前周期/previous上周期/before_n前N周期",
    )
    settle_n: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="settle_mode=before_n 的 N",
    )
    overtime_out_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default="to_salary", server_default="to_salary",
        comment="累计超时工时：to_salary全部转薪资/to_comp全部转调休/split限额拆分",
    )
    split_salary_hours: Mapped[Decimal | None] = mapped_column(
        Numeric(6, 1), nullable=True, comment="split：限最多 N 小时优先转薪资",
    )
    split_comp_hours: Mapped[Decimal | None] = mapped_column(
        Numeric(6, 1), nullable=True, comment="split：限最多 N 小时转调休，剩余结转下周期",
    )
    day_hours_ratio: Mapped[Decimal | None] = mapped_column(
        Numeric(4, 1), nullable=True, comment="折算比例：一天折算为 N 小时",
    )
    under_hours_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default="ignore", server_default="ignore",
        comment="不足工时：ignore不处理/defer挂账/comp_offset调休抵扣/comp_offset_overdraft透支",
    )
    defer_max_hours: Mapped[Decimal | None] = mapped_column(
        Numeric(6, 1), nullable=True, comment="defer：最多可挂账小时",
    )
    holiday_hours_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default="natural_day", server_default="natural_day",
        comment="节假日工时归属：natural_day按自然日拆分/schedule_day归属于排班日",
    )


class OutingRule(Base, TimestampMixin):
    """公出规则：出差/外出（W18 对标 iHR360《公出规则》文档）。

    最小时长/步长/最大时长；申请区间包含上下班时需打卡；
    时长计算是否包含休息日；适用范围。
    """

    __tablename__ = "outing_rule"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    kind: Mapped[str] = mapped_column(
        String(8), nullable=False, comment="trip出差/outing外出",
    )
    scope_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="all", server_default="all",
        comment="all全体/employee/position/department",
    )
    scope_values: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="active", server_default="active",
    )
    min_minutes: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="最小时长（分钟）",
    )
    step_minutes: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="步长（分钟）",
    )
    max_minutes: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="最大时长（分钟）",
    )
    punch_required: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
        comment="申请区间包含上班/下班时需打卡",
    )
    count_rest_days: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
        comment="时长计算包含休息日",
    )
