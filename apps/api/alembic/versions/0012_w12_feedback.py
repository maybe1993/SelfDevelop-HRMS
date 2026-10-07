"""W12 用户反馈整改：假期规则字段 + 考勤专项记录表。

Revision ID: 0012_w12_feedback
Revises: 0011_w11_feedback
Create Date: 2026-10

1. leave_type 增加假期规则字段（用户反馈⑪：假期管理太简单）：
   - gender_limit / gender_restriction  性别限制（产/陪产假按性别校验）
   - min_unit                           最小请假单位（day 整天 / half 半天 / hour 小时）
   - max_continuous_days                单次连续上限（0=不限）
   - max_days_per_request               单次申请上限（0=不限）
   - advance_notice_days                提前申请天数（0=不限制）
   - require_proof                      是否需要证明材料
   - is_marriage_leave 等不设——按 key 约定即可，不冗余建列

2. attendance_special 考勤专项记录表（用户反馈⑫：按类型分开的记录）：
   - special_type: overtime加班/business_trip出差/outing外出/compensatory调休
   - 独立于打卡记录，HR 录入或审批流落地，日报详情页聚合展示
"""
from alembic import op
import sqlalchemy as sa

revision = "0012_w12_feedback"
down_revision = "0011_w11_feedback"
branch_labels = None
depends_on = None


def _existing(table: str) -> set[str]:
    insp = sa.inspect(op.get_bind())
    if table not in set(insp.get_table_names()):
        return set()
    return {c["name"] for c in insp.get_columns(table)}


def upgrade() -> None:
    # ---- 假期类型规则字段（用户反馈⑪：假期规则可配置） ----
    cols = _existing("leave_type")
    if "gender_limit" not in cols:
        op.add_column(
            "leave_type",
            sa.Column("gender_limit", sa.String(8), nullable=False, server_default="none",
                      comment="none不限/male限男性/female限女性"),
        )
    if "min_unit" not in cols:
        op.add_column(
            "leave_type",
            sa.Column("min_unit", sa.String(8), nullable=False, server_default="day",
                      comment="day整天/half半天/hour小时"),
        )
    if "max_continuous_days" not in cols:
        op.add_column(
            "leave_type",
            sa.Column("max_continuous_days", sa.Numeric(6, 2), nullable=False, server_default="0",
                      comment="单次连续请假上限天数，0=不限"),
        )
    if "advance_notice_days" not in cols:
        op.add_column(
            "leave_type",
            sa.Column("advance_notice_days", sa.Integer(), nullable=False, server_default="0",
                      comment="需提前申请的天数，0=不限制"),
        )
    if "require_proof" not in cols:
        op.add_column(
            "leave_type",
            sa.Column("require_proof", sa.Boolean(), nullable=False, server_default=sa.text("false"),
                      comment="是否需要证明材料"),
        )

    # ---- 考勤专项记录（用户反馈⑫：打卡/加班/出差/外出分开记录） ----
    if "attendance_special" not in set(sa.inspect(op.get_bind()).get_table_names()):
        op.create_table(
            "attendance_special",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("employee_id", sa.Integer(),
                      sa.ForeignKey("employee.id", ondelete="CASCADE"), nullable=False),
            sa.Column("special_type", sa.String(16), nullable=False,
                      comment="overtime加班/business_trip出差/outing外出/compensatory调休"),
            sa.Column("start_date", sa.Date(), nullable=False),
            sa.Column("end_date", sa.Date(), nullable=False),
            sa.Column("start_minute", sa.Integer(), nullable=False, server_default="0",
                      comment="当日时段（分钟，相对 00:00）"),
            sa.Column("end_minute", sa.Integer(), nullable=False, server_default="1440"),
            sa.Column("hours", sa.Numeric(6, 2), nullable=True,
                      comment="单日小时数（加班/外出场景）"),
            sa.Column("reason", sa.Text(), nullable=True),
            sa.Column("destination", sa.String(128), nullable=True, comment="出差/外出目的地"),
            sa.Column("approval_instance_id", sa.Integer(), nullable=True,
                      comment="关联审批实例（可空）"),
            sa.Column("status", sa.String(16), nullable=False, server_default="approved",
                      comment="pending/approved/rejected/cancelled"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        )
        op.create_index("ix_attendance_special_emp", "attendance_special", ["employee_id"])
        op.create_index("ix_attendance_special_date", "attendance_special", ["start_date", "end_date"])
        op.create_index("ix_attendance_special_type", "attendance_special", ["special_type"])


def downgrade() -> None:
    op.drop_table("attendance_special")
    for col in ("gender_limit", "min_unit", "max_continuous_days",
                "advance_notice_days", "require_proof"):
        op.drop_column("leave_type", col)
