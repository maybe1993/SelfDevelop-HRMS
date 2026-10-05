"""W5 薪资管理：方案、薪资项、算薪任务、工资单、个税台账、调整单、工资条发放。

Revision ID: 0006_payroll
Revises: 0005_hr
Create Date: 2026-10-05
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0006_payroll"
down_revision = "0005_hr"
branch_labels = None
depends_on = None

# 金额统一 NUMERIC(18,4)：中间量留 4 位，最终量化到分（P5）
MONEY = sa.Numeric(18, 4)


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    existing = _tables()

    if "salary_scheme" not in existing:
        op.create_table(
            "salary_scheme",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("code", sa.String(32), nullable=False),
            sa.Column("name", sa.String(64), nullable=False),
            sa.Column("version", sa.String(16), nullable=False, server_default="v1"),
            sa.Column("status", sa.String(16), nullable=False, server_default="draft"),
            sa.Column("effective_from", sa.Date(), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("code", "version", name="uq_salary_scheme_code_version"),
        )

    if "salary_item" not in existing:
        op.create_table(
            "salary_item",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("scheme_id", sa.Integer(), sa.ForeignKey("salary_scheme.id", ondelete="CASCADE"), nullable=False),
            sa.Column("code", sa.String(32), nullable=False),
            sa.Column("name", sa.String(64), nullable=False),
            sa.Column("formula", sa.String(2000), nullable=False),
            sa.Column("item_type", sa.String(16), nullable=False, server_default="income"),
            sa.Column("calc_order", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("taxable", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("si_base_flag", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("hf_base_flag", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("allow_negative", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("validated_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("scheme_id", "code", name="uq_salary_item_scheme_code"),
        )
        op.create_index("ix_salary_item_scheme", "salary_item", ["scheme_id"])

    # 幂等键唯一（P4）：重复算薪不新建任务，也不重复累加个税台账
    if "payroll_task" not in existing:
        op.create_table(
            "payroll_task",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("period", sa.String(7), nullable=False),
            sa.Column("scheme_id", sa.Integer(), sa.ForeignKey("salary_scheme.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("status", sa.String(16), nullable=False, server_default="draft"),
            sa.Column("rule_version", sa.String(32), nullable=False, server_default="v1"),
            sa.Column("idempotency_key", sa.String(160), nullable=False),
            sa.Column("rule_snapshot", sa.Text(), nullable=True),
            sa.Column("employee_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("total_net", MONEY, nullable=True),
            sa.Column("total_tax", MONEY, nullable=True),
            sa.Column("created_by", sa.Integer(), nullable=True),
            sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("idempotency_key", name="uq_payroll_task_idempotency"),
        )
        op.create_index("ix_payroll_task_period", "payroll_task", ["period"])

    if "payroll_detail" not in existing:
        op.create_table(
            "payroll_detail",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("task_id", sa.Integer(), sa.ForeignKey("payroll_task.id", ondelete="CASCADE"), nullable=False),
            sa.Column("employee_id", sa.Integer(), sa.ForeignKey("employee.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("period", sa.String(7), nullable=False),
            sa.Column("gross_pay", MONEY, nullable=False, server_default="0"),
            sa.Column("si_employee", MONEY, nullable=False, server_default="0"),
            sa.Column("hf_employee", MONEY, nullable=False, server_default="0"),
            sa.Column("taxable_income", MONEY, nullable=False, server_default="0"),
            sa.Column("tax", MONEY, nullable=False, server_default="0"),
            sa.Column("other_deduction", MONEY, nullable=False, server_default="0"),
            sa.Column("net_pay", MONEY, nullable=False, server_default="0"),
            sa.Column("status", sa.String(16), nullable=False, server_default="draft"),
            sa.Column("original_detail_id", sa.Integer(), nullable=True),
            sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("task_id", "employee_id", name="uq_payroll_detail_task_emp"),
        )
        op.create_index("ix_payroll_detail_period", "payroll_detail", ["period"])

    # 存 formula_used：历史工资单必须能回答"这个数怎么算出来的"
    if "payroll_detail_item" not in existing:
        op.create_table(
            "payroll_detail_item",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("detail_id", sa.Integer(), sa.ForeignKey("payroll_detail.id", ondelete="CASCADE"), nullable=False),
            sa.Column("item_code", sa.String(32), nullable=False),
            sa.Column("item_name", sa.String(64), nullable=False),
            sa.Column("amount", MONEY, nullable=False, server_default="0"),
            sa.Column("item_type", sa.String(16), nullable=False, server_default="income"),
            sa.Column("formula_used", sa.String(2000), nullable=True),
            sa.Column("rule_version", sa.String(32), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )

    # 个税台账：只在锁定时累加；version 为乐观锁
    if "tax_ledger" not in existing:
        op.create_table(
            "tax_ledger",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("employee_id", sa.Integer(), sa.ForeignKey("employee.id", ondelete="CASCADE"), nullable=False),
            sa.Column("tax_year", sa.Integer(), nullable=False),
            sa.Column("cumulative_income", MONEY, nullable=False, server_default="0"),
            sa.Column("cumulative_special_deduction", MONEY, nullable=False, server_default="0"),
            sa.Column("cumulative_special_additional", MONEY, nullable=False, server_default="0"),
            sa.Column("cumulative_other_deduction", MONEY, nullable=False, server_default="0"),
            sa.Column("cumulative_tax_paid", MONEY, nullable=False, server_default="0"),
            sa.Column("months_paid", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("employee_id", "tax_year", name="uq_tax_ledger_emp_year"),
        )

    if "payroll_adjustment" not in existing:
        op.create_table(
            "payroll_adjustment",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("detail_id", sa.Integer(), sa.ForeignKey("payroll_detail.id", ondelete="CASCADE"), nullable=False),
            sa.Column("adjust_type", sa.String(16), nullable=False, server_default="correction"),
            sa.Column("amount", MONEY, nullable=False, server_default="0"),
            sa.Column("tax_effect", MONEY, nullable=False, server_default="0"),
            sa.Column("reason", sa.Text(), nullable=False),
            sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
            sa.Column("approval_instance_id", sa.Integer(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )

    if "payslip_issue" not in existing:
        op.create_table(
            "payslip_issue",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("detail_id", sa.Integer(), sa.ForeignKey("payroll_detail.id", ondelete="CASCADE"), nullable=False),
            sa.Column("employee_id", sa.Integer(), sa.ForeignKey("employee.id", ondelete="CASCADE"), nullable=False),
            sa.Column("issue_channel", sa.String(16), nullable=False, server_default="onsite"),
            sa.Column("issued_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("acknowledged", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )


def downgrade() -> None:
    existing = _tables()
    for table in (
        "payslip_issue", "payroll_adjustment", "tax_ledger",
        "payroll_detail_item", "payroll_detail", "payroll_task",
        "salary_item", "salary_scheme",
    ):
        if table in existing:
            op.drop_table(table)