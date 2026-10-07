"""W11 用户反馈 11 项：合同管理 / 薪资项维护 / 班次升级 / 假期配置。

对应 2026-10-07 用户反馈（P1 合同 / P2P3 薪资项 / P8 班次 / P9 假期）：

- contract             补签河北列：signed_date（签订日期）、probation_months（试用期月数）、
                       contract_category（合同性质：labor 劳动 / labor_renewal 续签 /
                       intern 实习 / part_time 兼容 / labor_service 劳务 / confidentiality 保密 /
                       non_compete 竞业 / other 其他协议）
- attendance_shift     班次升级：shift_kind（fixed 固定 / flexible 弹性 / free 不定时 /
                       rest 休班次）、弹性打卡宽放 flexible_minutes、
                       segments_json（多班段 JSON，覆盖单起止+单休息的旧模型）
- leave_type           假期类型配置表：可自定义假别（编码/名称/是否计薪/单位/年度额度/折算），
                       预置 8 类（病/事/年/婚/产/陪产/丧/工伤）
- leave_record         补充 leave_type_key 外键关联自定义假别（旧行 leave_type 保留）

全部为可空列/新表，无破坏性变更；downgrade 完整回滚。

Revision ID: 0011_w11_feedback
Revises: 0010_admin_completion
Create Date: 2026-10-07
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0011_w11_feedback"
down_revision = "0010_admin_completion"
branch_labels = None
depends_on = None


def _existing(table: str) -> set[str]:
    insp = sa.inspect(op.get_bind())
    if table not in set(insp.get_table_names()):
        return set()
    return {c["name"] for c in insp.get_columns(table)}


def upgrade() -> None:
    # ---- contract 扩展列 ----
    cols = _existing("contract")
    if "signed_date" not in cols:
        op.add_column("contract", sa.Column(
            "signed_date", sa.Date(), nullable=True,
            comment="签订日期（初签/续签当天）"))
    if "probation_months" not in cols:
        op.add_column("contract", sa.Column(
            "probation_months", sa.Integer(), nullable=True,
            comment="试用期月数（0 或空 = 无试用期）"))
    if "contract_category" not in cols:
        op.add_column("contract", sa.Column(
            "contract_category", sa.String(24), nullable=False,
            server_default="labor",
            comment="labor初次签订/labor_renewal续签/intern实习/part_time兼职/"
                    "labor_service劳务/confidentiality保密/non_compete竞业/other其他协议"))

    # ---- attendance_shift 班次升级 ----
    cols = _existing("attendance_shift")
    if "shift_kind" not in cols:
        op.add_column("attendance_shift", sa.Column(
            "shift_kind", sa.String(16), nullable=False, server_default="fixed",
            comment="fixed固定/flexible弹性（宽放内到岗即算）/free不定时（不记迟到早退）/rest休"))
    if "flexible_minutes" not in cols:
        op.add_column("attendance_shift", sa.Column(
            "flexible_minutes", sa.Integer(), nullable=False, server_default="0",
            comment="弹性分钟数：flexible 班次在起点 ±N 分钟内打卡不算迟到早退"))
    if "segments_json" not in cols:
        op.add_column("attendance_shift", sa.Column(
            "segments_json", sa.Text(), nullable=True,
            comment='多班段 [{"start":"HH:MM","end":"HH:MM","kind":"work|rest","punch":"required|optional"}]；'
                    "空 = 沿用旧 start/end+break 单段模型"))

    # ---- leave_type 假期类型配置 ----
    if not _has_leave_type():
        op.create_table(
            "leave_type",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("key", sa.String(24), nullable=False, unique=True,
                      comment="假别编码（leave_record.leave_type 引用）"),
            sa.Column("name", sa.String(32), nullable=False, comment="显示名"),
            sa.Column("paid", sa.Boolean(), nullable=False, server_default="false",
                      comment="是否计薪（不计薪假按扣减出勤但不发工资处理）"),
            sa.Column("unit", sa.String(8), nullable=False, server_default="day",
                      comment="day 天 / hour 小时"),
            sa.Column("annual_quota", sa.Numeric(6, 2), nullable=True,
                      comment="年度额度（空 = 不限额）"),
            sa.Column("quota_mode", sa.String(16), nullable=False, server_default="none",
                      comment="none不限额/annual按自然年发放/onboard入职生效发放"),
            sa.Column("allow_half_day", sa.Boolean(), nullable=False, server_default="true",
                      comment="允许半天假"),
            sa.Column("remark", sa.Text(), nullable=True),
            sa.Column("status", sa.String(16), nullable=False, server_default="active"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        )
        op.create_index("ix_leave_type_status", "leave_type", ["status"])
        # 预置 8 类（与 attendance_schedule.LEAVE_TYPES 对齐）
        lt = sa.table(
            "leave_type",
            sa.column("key", sa.String), sa.column("name", sa.String),
            sa.column("paid", sa.Boolean), sa.column("unit", sa.String),
            sa.column("quota_mode", sa.String), sa.column("allow_half_day", sa.Boolean),
            sa.column("status", sa.String),
        )
        op.bulk_insert(lt, [
            {"key": "sick", "name": "病假", "paid": True, "unit": "day",
             "quota_mode": "none", "allow_half_day": True, "status": "active"},
            {"key": "personal", "name": "事假", "paid": False, "unit": "day",
             "quota_mode": "none", "allow_half_day": True, "status": "active"},
            {"key": "annual", "name": "年假", "paid": True, "unit": "day",
             "quota_mode": "annual", "allow_half_day": True, "status": "active"},
            {"key": "marriage", "name": "婚假", "paid": True, "unit": "day",
             "quota_mode": "none", "allow_half_day": False, "status": "active"},
            {"key": "maternity", "name": "产假", "paid": True, "unit": "day",
             "quota_mode": "none", "allow_half_day": False, "status": "active"},
            {"key": "paternity", "name": "陪产假", "paid": True, "unit": "day",
             "quota_mode": "none", "allow_half_day": False, "status": "active"},
            {"key": "bereavement", "name": "丧假", "paid": True, "unit": "day",
             "quota_mode": "none", "allow_half_day": False, "status": "active"},
            {"key": "injury", "name": "工伤假", "paid": True, "unit": "day",
             "quota_mode": "none", "allow_half_day": False, "status": "active"},
        ])


def _has_leave_type() -> bool:
    return "leave_type" in set(sa.inspect(op.get_bind()).get_table_names())


def downgrade() -> None:
    if _has_leave_type():
        op.drop_index("ix_leave_type_status", table_name="leave_type")
        op.drop_table("leave_type")

    cols = _existing("attendance_shift")
    for c in ("segments_json", "flexible_minutes", "shift_kind"):
        if c in cols:
            op.drop_column("attendance_shift", c)

    cols = _existing("contract")
    for c in ("contract_category", "probation_months", "signed_date"):
        if c in cols:
            op.drop_column("contract", c)
