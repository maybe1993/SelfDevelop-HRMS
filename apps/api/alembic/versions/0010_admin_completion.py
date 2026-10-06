"""W10 管理后台补全：用户管理 / 角色管理 / 排班计划 / 节假日 / 请假记录。

对应 2026-10-06 用户反馈的 7 项问题（P2/P5/P6/P7 后端落表）：

- app_user            补充 display_name（登录页显示中文姓名，与花名册对应）
- role                补充 data_scope_type（角色级数据范围：company/dept/...）
- shift_schedule      排班计划（员工 × 日期 → 班次），制造业倒班的核心表
- holiday_calendar    法定节假日 + 调休补班日（国务院年度表，HR 可维护）
- leave_record        请假记录（假别/时段/审批状态），重算考勤时联动扣减

无破坏性变更：全部为新增表/可空列，downgrade 完整回滚。

Revision ID: 0010_admin_completion
Revises: 0009_flow_timestamps
Create Date: 2026-10-06
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0010_admin_completion"
down_revision = "0009_flow_timestamps"
branch_labels = None
depends_on = None


def _existing(table: str) -> set[str]:
    insp = sa.inspect(op.get_bind())
    tables = set(insp.get_table_names())
    if table not in tables:
        return set()
    return {c["name"] for c in insp.get_columns(table)}


def _has_table(table: str) -> bool:
    insp = sa.inspect(op.get_bind())
    return table in set(insp.get_table_names())


def upgrade() -> None:
    # ---- app_user.display_name（可空，回填用） ----
    cols = _existing("app_user")
    if "display_name" not in cols:
        op.add_column(
            "app_user",
            sa.Column("display_name", sa.String(64), nullable=True,
                      comment="显示名（通常为员工姓名）"),
        )

    # ---- role.data_scope_type（角色级数据范围） ----
    cols = _existing("role")
    if "data_scope_type" not in cols:
        op.add_column(
            "role",
            sa.Column("data_scope_type", sa.String(32), nullable=False,
                      server_default="company",
                      comment="self/dept/dept_and_children/dept_custom/company"),
        )

    # ---- shift_schedule 排班计划 ----
    if not _has_table("shift_schedule"):
        op.create_table(
            "shift_schedule",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("employee_id", sa.Integer(),
                      sa.ForeignKey("employee.id", ondelete="CASCADE"), nullable=False),
            sa.Column("work_date", sa.Date(), nullable=False),
            sa.Column("shift_id", sa.Integer(),
                      sa.ForeignKey("attendance_shift.id", ondelete="CASCADE"), nullable=False),
            sa.Column("source", sa.String(16), nullable=False, server_default="manual",
                      comment="manual/cycle/import"),
            sa.Column("created_at", sa.DateTime(timezone=True),
                      server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True),
                      server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("employee_id", "work_date", name="uq_shift_schedule_emp_date"),
        )
        op.create_index("ix_shift_schedule_date", "shift_schedule", ["work_date"])

    # ---- holiday_calendar 法定节假日/调休 ----
    if not _has_table("holiday_calendar"):
        op.create_table(
            "holiday_calendar",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("holiday_date", sa.Date(), nullable=False, unique=True),
            sa.Column("kind", sa.String(16), nullable=False,
                      comment="holiday法定节假日/workday调休补班日"),
            sa.Column("name", sa.String(64), nullable=True, comment="如：国庆节、中秋调休补班"),
            sa.Column("year", sa.Integer(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True),
                      server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True),
                      server_default=sa.func.now(), nullable=False),
        )
        op.create_index("ix_holiday_calendar_year", "holiday_calendar", ["year"])

    # ---- leave_record 请假记录 ----
    if not _has_table("leave_record"):
        op.create_table(
            "leave_record",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("employee_id", sa.Integer(),
                      sa.ForeignKey("employee.id", ondelete="CASCADE"), nullable=False),
            sa.Column("leave_type", sa.String(16), nullable=False,
                      comment="sick/personal/annual/marriage/maternity/paternity/bereavement/injury/work_related_injury"),
            sa.Column("start_date", sa.Date(), nullable=False),
            sa.Column("end_date", sa.Date(), nullable=False),
            sa.Column("start_minute", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("end_minute", sa.Integer(), nullable=False, server_default="1440"),
            sa.Column("leave_days", sa.Numeric(6, 2), nullable=False, server_default="1"),
            sa.Column("reason", sa.Text(), nullable=True),
            sa.Column("approval_instance_id", sa.Integer(), nullable=True,
                      comment="关联审批实例（可空=HR 代录）"),
            sa.Column("status", sa.String(16), nullable=False, server_default="pending",
                      comment="pending/approved/rejected/cancelled"),
            sa.Column("created_at", sa.DateTime(timezone=True),
                      server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True),
                      server_default=sa.func.now(), nullable=False),
        )
        op.create_index("ix_leave_record_emp", "leave_record", ["employee_id"])
        op.create_index("ix_leave_record_date", "leave_record", ["start_date", "end_date"])


def downgrade() -> None:
    if _has_table("leave_record"):
        op.drop_table("leave_record")
    if _has_table("holiday_calendar"):
        op.drop_table("holiday_calendar")
    if _has_table("shift_schedule"):
        op.drop_table("shift_schedule")
    cols = _existing("role")
    if "data_scope_type" in cols:
        op.drop_column("role", "data_scope_type")
    cols = _existing("app_user")
    if "display_name" in cols:
        op.drop_column("app_user", "display_name")
