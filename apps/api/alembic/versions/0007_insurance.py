"""W6 社保福利：参保地政策、员工参保方案、社保缴纳年度基數。

Revision ID: 0007_insurance
Revises: 0006_payroll
Create Date: 2026-10-06
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0007_insurance"
down_revision = "0006_payroll"
branch_labels = None
depends_on = None

# 金额/基数统一 NUMERIC(18,4)（与 0006 一致）
MONEY = sa.Numeric(18, 4)
RATE = sa.Numeric(8, 6)  # 比例：0.000000 ~ 9.999999


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    existing = _tables()

    # 参保地政策（生效日期化版本，禁止覆盖已被锁定工资引用的历史）
    if "si_policy" not in existing:
        op.create_table(
            "si_policy",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("code", sa.String(32), nullable=False),
            sa.Column("name", sa.String(64), nullable=False),
            sa.Column("effective_from", sa.Date(), nullable=False),
            sa.Column("status", sa.String(16), nullable=False, server_default="active"),
            sa.Column("remark", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("code", "effective_from", name="uq_si_policy_code_eff"),
        )

    # 政策下的险种费率（养老/医疗/失业/工伤/生育/公积金）
    if "si_policy_rate" not in existing:
        op.create_table(
            "si_policy_rate",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("policy_id", sa.Integer(), sa.ForeignKey("si_policy.id", ondelete="CASCADE"), nullable=False),
            sa.Column("kind", sa.String(16), nullable=False),
            sa.Column("employee_rate", RATE, nullable=False),
            sa.Column("employer_rate", RATE, nullable=False),
            sa.Column("base_floor", MONEY, nullable=False),
            sa.Column("base_ceiling", MONEY, nullable=False),
            sa.Column("remark", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("policy_id", "kind", name="uq_si_rate_policy_kind"),
        )

    # 员工参保方案：某人某日起在哪个参保地、申报基数多少
    if "employee_insurance" not in existing:
        op.create_table(
            "employee_insurance",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("employee_id", sa.Integer(), sa.ForeignKey("employee.id", ondelete="CASCADE"), nullable=False),
            sa.Column("policy_id", sa.Integer(), sa.ForeignKey("si_policy.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("effective_from", sa.Date(), nullable=False),
            sa.Column("effective_to", sa.Date(), nullable=True),
            sa.Column("declared_base", MONEY, nullable=False),
            # 当年是否已申报调整过基数（年度调基用，防重复申报）
            sa.Column("base_year", sa.Integer(), nullable=False),
            sa.Column("status", sa.String(16), nullable=False, server_default="active"),
            sa.Column("remark", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Index("ix_employee_insurance_emp", "employee_id"),
        )


def downgrade() -> None:
    existing = _tables()
    if "employee_insurance" in existing:
        op.drop_table("employee_insurance")
    if "si_policy_rate" in existing:
        op.drop_table("si_policy_rate")
    if "si_policy" in existing:
        op.drop_table("si_policy")
