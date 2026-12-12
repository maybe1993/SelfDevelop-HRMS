"""W5 薪资管理：方案、薪资项、算薪任务、工资单、个税台账、调整单。

对应 docs/design/payroll-engine.md §3。

核心不变量（靠数据库约束保证，不只靠应用层）：
- **锁定后只增不改**（P3）：payroll_detail 的 status 只能 draft → locked，
  重开/修正必须走 payroll_adjustment 追加，不覆盖历史。
- **精度前置**（P5）：金额一律 NUMERIC(18,4)，从第一次写入就定精度——
  中间量要留 4 位（如日薪 1000.00/小时会有余数），最终金额再量化到分。
- **幂等**（P4）：payroll_task.idempotency_key 唯一，重复算薪不重复累加台账。
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Optional
from decimal import Decimal

from sqlalchemy import (
    Boolean, CheckConstraint, Date, DateTime, JSON, ForeignKey, ForeignKeyConstraint, Index, Integer,
    Numeric, String, Text, UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin

# 金额统一精度：中间量 4 位，最终量化到分
MONEY = Numeric(18, 4)


class SalaryScheme(Base, TimestampMixin):
    """薪资结构方案（如"标准月薪方案""计件混合方案"）。"""

    __tablename__ = "salary_scheme"
    __table_args__ = (
        UniqueConstraint("code", "version", name="uq_salary_scheme_code_version"),
        CheckConstraint(
            "(day_count_mode = 'workdays' AND work_calendar_id IS NOT NULL) OR "
            "(day_count_mode IN ('fixed_21_75', 'calendar_days', 'scheduled_days') AND work_calendar_id IS NULL)",
            name="day_count_calendar",
        ),
        CheckConstraint("daily_work_hours > 0 AND daily_work_hours <= 24", name="daily_work_hours"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[str] = mapped_column(String(16), nullable=False, default="v1")

    # draft草稿 / published已发布 / disabled已停用
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft", server_default="draft")
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    daily_work_hours: Mapped[Decimal] = mapped_column(
        Numeric(4, 2), nullable=False, default=Decimal("8.00"), server_default="8.00",
    )
    day_count_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default="fixed_21_75", server_default="fixed_21_75",
    )
    work_calendar_id: Mapped[int | None] = mapped_column(
        ForeignKey("work_calendar.id", ondelete="RESTRICT"),
    )

    description: Mapped[str | None] = mapped_column(Text, nullable=True)


class SalaryItem(Base, TimestampMixin):
    """薪资项定义（公式可配置）。

    发布时必须通过 payroll_calc.validate_graph 的 7 项静态校验。
    """

    __tablename__ = "salary_item"
    __table_args__ = (
        UniqueConstraint("scheme_id", "code", name="uq_salary_item_scheme_code"),
        Index("ix_salary_item_scheme", "scheme_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    scheme_id: Mapped[int] = mapped_column(
        ForeignKey("salary_scheme.id", ondelete="CASCADE"), nullable=False
    )

    code: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    formula: Mapped[str] = mapped_column(String(2000), nullable=False)

    # income收入 / deduction扣款 / statistical统计展示 / tax税
    item_type: Mapped[str] = mapped_column(String(16), nullable=False, default="income", server_default="income")
    calc_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")

    taxable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    si_base_flag: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    hf_base_flag: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    allow_negative: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")

    # 发布校验通过后记录校验时间，便于追溯"这批公式什么时候被验过"
    validated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PayrollTask(Base, TimestampMixin):
    """算薪任务（期间 + 方案）。

    P4 幂等：idempotency_key = 方案 + 期间 + 规则版本，
    唯一约束保证重复触发不产生第二个任务，也不重复累加个税台账。
    """

    __tablename__ = "payroll_task"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_payroll_task_idempotency"),
        Index("ix_payroll_task_period", "period"),
        CheckConstraint('(locked_by_user_id IS NULL) = (locked_by_login IS NULL) '
                        'AND (locked_by_user_id IS NULL OR locked_at IS NOT NULL)', name='payroll_lock_operator_pair'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # YYYY-MM
    period: Mapped[str] = mapped_column(String(7), nullable=False)
    scheme_id: Mapped[int] = mapped_column(
        ForeignKey("salary_scheme.id", ondelete="RESTRICT"), nullable=False
    )

    # draft草稿 / calculated试算完成 / locked已锁定 / void已作废
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft", server_default="draft")

    rule_version: Mapped[str] = mapped_column(String(32), nullable=False, default="v1")
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)

    # 输入快照（P2）：锁定后即使主数据变了，历史工资也能解释
    rule_snapshot: Mapped[str | None] = mapped_column(Text, nullable=True)

    employee_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    total_net: Mapped[Optional[MONEY]] = mapped_column(MONEY, nullable=True)
    total_tax: Mapped[Optional[MONEY]] = mapped_column(MONEY, nullable=True)

    created_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 锁定时的账号独立留存，以后改名或停用账号仍可核对。
    locked_by_user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    locked_by_login: Mapped[str | None] = mapped_column(String(64), nullable=True)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PayrollMonthStart(Base):
    """员工的该工资月曾成功试算，独立于方案、任务和草稿的存续。"""

    __tablename__ = "payroll_month_start"
    __table_args__ = (
        CheckConstraint(
            "period ~ '^[0-9]{4}-(0[1-9]|1[0-2])$' AND left(period, 4) <> '0000'",
            name="valid_period",
        ),
    )

    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="CASCADE"), primary_key=True,
    )
    period: Mapped[str] = mapped_column(String(7), primary_key=True)


class PayrollDetail(Base, TimestampMixin):
    """每个批次每名员工按版本保存工资明细。"""

    __tablename__ = "payroll_detail"
    __table_args__ = (
        UniqueConstraint("task_id", "employee_id", "revision_no", name="uq_payroll_detail_task_emp_revision"),
        UniqueConstraint("task_id", "employee_id", "id", name="uq_payroll_detail_task_emp_identity"),
        CheckConstraint("revision_no >= 1 AND (revision_no = 1 OR "
                        "(original_detail_id IS NOT NULL AND original_detail_id <> id))", name="valid_revision"),
        Index("ix_payroll_detail_period", "period"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int] = mapped_column(
        ForeignKey("payroll_task.id", ondelete="CASCADE"), nullable=False
    )
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="RESTRICT"), nullable=False
    )
    period: Mapped[str] = mapped_column(String(7), nullable=False)
    revision_no: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")

    gross_pay: Mapped[MONEY] = mapped_column(MONEY, nullable=False, default=Decimal("0"))
    si_employee: Mapped[MONEY] = mapped_column(MONEY, nullable=False, default=Decimal("0"))
    hf_employee: Mapped[MONEY] = mapped_column(MONEY, nullable=False, default=Decimal("0"))
    taxable_income: Mapped[MONEY] = mapped_column(MONEY, nullable=False, default=Decimal("0"))
    tax: Mapped[MONEY] = mapped_column(MONEY, nullable=False, default=Decimal("0"))
    other_deduction: Mapped[MONEY] = mapped_column(MONEY, nullable=False, default=Decimal("0"))
    net_pay: Mapped[MONEY] = mapped_column(MONEY, nullable=False, default=Decimal("0"))

    # draft草稿 / locked已锁定 / adjusted已调整
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft", server_default="draft")

    insurance_basis: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    salary_rate_basis: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    attendance_period_basis: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    attendance_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    absence_payroll_basis: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    piecework_payroll_basis: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    comprehensive_hours_basis: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    annual_payroll_basis: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    sick_leave_pay_basis: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    tax_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    # 调整后指向原单（P3：不覆盖，只追加）
    original_detail_id: Mapped[int | None] = mapped_column(
        ForeignKey("payroll_detail.id", ondelete="SET NULL"), nullable=True
    )
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PayrollCurrentDetail(Base):
    """同一工资批次中每名员工正在采用的明细。"""

    __tablename__ = "payroll_current_detail"
    __table_args__ = (
        ForeignKeyConstraint(
            ("task_id", "employee_id", "detail_id"),
            ("payroll_detail.task_id", "payroll_detail.employee_id", "payroll_detail.id"),
            name="fk_payroll_current_detail_owner", ondelete="CASCADE",
        ),
    )

    task_id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(primary_key=True)
    detail_id: Mapped[int]


class PayrollDetailItem(Base, TimestampMixin):
    """工资单明细项——可解释性的载体。

    存 formula_used 而非只存金额：任意历史工资单都要能回答
    "这个数字是怎么算出来的"。
    """

    __tablename__ = "payroll_detail_item"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    detail_id: Mapped[int] = mapped_column(
        ForeignKey("payroll_detail.id", ondelete="CASCADE"), nullable=False
    )
    item_code: Mapped[str] = mapped_column(String(32), nullable=False)
    item_name: Mapped[str] = mapped_column(String(64), nullable=False)
    amount: Mapped[MONEY] = mapped_column(MONEY, nullable=False, default=Decimal("0"))
    item_type: Mapped[str] = mapped_column(String(16), nullable=False, default="income")
    formula_used: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    rule_version: Mapped[str | None] = mapped_column(String(32), nullable=True)


class TaxLedger(Base, TimestampMixin):
    """个税累计台账（年度每人一行）。

    只在**锁定时**累加（P3/P4）。试算不得写入。
    """

    __tablename__ = "tax_ledger"
    __table_args__ = (
        UniqueConstraint("employee_id", "tax_year", name="uq_tax_ledger_emp_year"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="CASCADE"), nullable=False
    )
    tax_year: Mapped[int] = mapped_column(Integer, nullable=False)

    cumulative_income: Mapped[MONEY] = mapped_column(MONEY, nullable=False, default=Decimal("0"))
    cumulative_tax_free: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    tax_basis: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    cumulative_special_deduction: Mapped[MONEY] = mapped_column(MONEY, nullable=False, default=Decimal("0"))
    cumulative_special_additional: Mapped[MONEY] = mapped_column(MONEY, nullable=False, default=Decimal("0"))
    cumulative_other_deduction: Mapped[MONEY] = mapped_column(MONEY, nullable=False, default=Decimal("0"))
    cumulative_tax_paid: Mapped[MONEY] = mapped_column(MONEY, nullable=False, default=Decimal("0"))
    # 已发薪月份数，决定减除费用 5000×N
    months_paid: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")

    # 乐观锁：并发锁定同一人同一年度时防止丢更新
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")


class PayrollAdjustment(Base, TimestampMixin):
    """调整单（锁定后的修正，P3）。

    锁定后不覆盖原单，只追加调整单；最终净额 = 原单 + 调整单。
    """

    __tablename__ = "payroll_adjustment"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    detail_id: Mapped[int] = mapped_column(
        ForeignKey("payroll_detail.id", ondelete="CASCADE"), nullable=False
    )
    # supplement补发 / reversal冲回 / correction修正
    adjust_type: Mapped[str] = mapped_column(String(16), nullable=False, default="correction")
    amount: Mapped[MONEY] = mapped_column(MONEY, nullable=False, default=Decimal("0"))
    tax_effect: Mapped[MONEY] = mapped_column(MONEY, nullable=False, default=Decimal("0"))
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending", server_default="pending")
    approval_instance_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class PayslipIssue(Base, TimestampMixin):
    """工资条发放记录。"""

    __tablename__ = "payslip_issue"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    detail_id: Mapped[int] = mapped_column(
        ForeignKey("payroll_detail.id", ondelete="CASCADE"), nullable=False
    )
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="CASCADE"), nullable=False
    )
    # onsite站内 / download下载 / email邮件
    issue_channel: Mapped[str] = mapped_column(String(16), nullable=False, default="onsite")
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # 员工是否已确认查看
    acknowledged: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
