"""W4 考勤：打卡记录、导入批次、日考勤汇总、班次、考勤规则。

Revision ID: 0004_attendance
Revises: 0003_approval_engine
Create Date: 2026-10-05
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0004_attendance"
down_revision = "0003_approval_engine"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table: str) -> set[str]:
    insp = sa.inspect(op.get_bind())
    if table not in insp.get_table_names():
        return set()
    return {c["name"] for c in insp.get_columns(table)}


def upgrade() -> None:
    existing = _tables()

    # 班次：规则可配置，不硬编码
    if "attendance_shift" not in existing:
        op.create_table(
            "attendance_shift",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("code", sa.String(32), nullable=False),
            sa.Column("name", sa.String(64), nullable=False),
            sa.Column("start_minute", sa.Integer(), nullable=False),
            sa.Column("end_minute", sa.Integer(), nullable=False),
            sa.Column("crosses_midnight", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("break_start_minute", sa.Integer(), nullable=True),
            sa.Column("break_end_minute", sa.Integer(), nullable=True),
            sa.Column("standard_minutes", sa.Integer(), nullable=False, server_default="480"),
            sa.Column("late_tolerance_minutes", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("early_tolerance_minutes", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("status", sa.String(16), nullable=False, server_default="active"),
            sa.Column("remark", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("code", name="uq_attendance_shift_code"),
        )

    # 考勤规则：倍率与折算口径全部参数化
    if "attendance_rule" not in existing:
        op.create_table(
            "attendance_rule",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("code", sa.String(32), nullable=False),
            sa.Column("version", sa.String(16), nullable=False),
            sa.Column("effective_from", sa.Date(), nullable=False),
            sa.Column("workday_ot_rate", sa.Numeric(6, 3), nullable=False, server_default="1.500"),
            sa.Column("restday_ot_rate", sa.Numeric(6, 3), nullable=False, server_default="2.000"),
            sa.Column("holiday_ot_rate", sa.Numeric(6, 3), nullable=False, server_default="3.000"),
            sa.Column("standard_workdays", sa.Numeric(6, 2), nullable=False, server_default="21.71"),
            sa.Column("daily_work_hours", sa.Numeric(6, 2), nullable=False, server_default="8.00"),
            sa.Column("status", sa.String(16), nullable=False, server_default="active"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )

    # 导入批次
    if "attendance_import_batch" not in existing:
        op.create_table(
            "attendance_import_batch",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("batch_no", sa.String(120), nullable=False),
            sa.Column("source_system", sa.String(32), nullable=False),
            sa.Column("client_batch_no", sa.String(120), nullable=True),
            sa.Column("mapping_version", sa.String(32), nullable=False, server_default="v1"),
            sa.Column("work_date", sa.Date(), nullable=True),
            sa.Column("status", sa.String(16), nullable=False, server_default="success"),
            sa.Column("total_rows", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("success_rows", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("duplicate_rows", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("failed_rows", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("errors", sa.Text(), nullable=True),
            sa.Column("submitted_by", sa.Integer(), sa.ForeignKey("employee.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("batch_no", name="uq_attendance_import_batch_batch_no"),
        )

    # 打卡记录：(source_system, external_id) 唯一 → 数据库层兜底幂等
    if "punch_record" not in existing:
        op.create_table(
            "punch_record",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("employee_id", sa.Integer(), sa.ForeignKey("employee.id", ondelete="CASCADE"), nullable=False),
            sa.Column("work_date", sa.Date(), nullable=False),
            sa.Column("punch_type", sa.String(16), nullable=False, server_default="punch_in"),
            sa.Column("punch_minute", sa.Integer(), nullable=False),
            sa.Column("source_system", sa.String(32), nullable=False, server_default="manual"),
            sa.Column("external_id", sa.String(128), nullable=False),
            sa.Column("content_hash", sa.String(64), nullable=False),
            sa.Column("import_batch_id", sa.Integer(), sa.ForeignKey("attendance_import_batch.id", ondelete="SET NULL"), nullable=True),
            sa.Column("manually_corrected", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("remark", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("source_system", "external_id", name="uq_punch_record_source_external"),
        )
        op.create_index("ix_punch_record_emp_date", "punch_record", ["employee_id", "work_date"])
        op.create_index("ix_punch_record_date", "punch_record", ["work_date"])

    # 日考勤汇总：算薪快照依据，历史不被改写
    if "daily_attendance" not in existing:
        op.create_table(
            "daily_attendance",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("employee_id", sa.Integer(), sa.ForeignKey("employee.id", ondelete="CASCADE"), nullable=False),
            sa.Column("work_date", sa.Date(), nullable=False),
            sa.Column("shift_id", sa.Integer(), sa.ForeignKey("attendance_shift.id", ondelete="SET NULL"), nullable=True),
            sa.Column("standard_minutes", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("actual_minutes", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("workday_ot_minutes", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("restday_ot_minutes", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("holiday_ot_minutes", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("late_minutes", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("early_leave_minutes", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("is_absent", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("is_missing_punch", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("exceptions", sa.String(255), nullable=True),
            sa.Column("leave_minutes", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("rule_version", sa.String(32), nullable=True),
            sa.Column("calculated_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("employee_id", "work_date", name="uq_daily_attendance_emp_date"),
        )
        op.create_index("ix_daily_attendance_date", "daily_attendance", ["work_date"])


def downgrade() -> None:
    existing = _tables()
    for table in (
        "daily_attendance",
        "punch_record",
        "attendance_import_batch",
        "attendance_rule",
        "attendance_shift",
    ):
        if table in existing:
            op.drop_table(table)
