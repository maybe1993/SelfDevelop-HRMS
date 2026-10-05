"""W3 人事管理：岗位、人事档案、合同、生命周期事件、薪资档案。

Revision ID: 0005_hr
Revises: 0004_attendance
Create Date: 2026-10-05
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0005_hr"
down_revision = "0004_attendance"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    existing = _tables()

    if "position" not in existing:
        op.create_table(
            "position",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("code", sa.String(32), nullable=False),
            sa.Column("name", sa.String(64), nullable=False),
            sa.Column("level", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("sequence", sa.String(32), nullable=True),
            sa.Column("status", sa.String(16), nullable=False, server_default="active"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("code", name="uq_position_code"),
        )

    if "personnel_profile" not in existing:
        op.create_table(
            "personnel_profile",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("employee_id", sa.Integer(), sa.ForeignKey("employee.id", ondelete="CASCADE"), nullable=False, unique=True),
            sa.Column("id_card", sa.String(32), nullable=True),
            sa.Column("gender", sa.String(8), nullable=True),
            sa.Column("birth_date", sa.Date(), nullable=True),
            sa.Column("phone", sa.String(32), nullable=True),
            sa.Column("email", sa.String(128), nullable=True),
            sa.Column("address", sa.Text(), nullable=True),
            sa.Column("emergency_contact", sa.String(64), nullable=True),
            sa.Column("emergency_phone", sa.String(32), nullable=True),
            sa.Column("previous_employer", sa.String(128), nullable=True),
            sa.Column("remark", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )

    # 合同：end_date 可空（无固定期限），terminated 避免对已解除合同误报警报
    if "contract" not in existing:
        op.create_table(
            "contract",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("employee_id", sa.Integer(), sa.ForeignKey("employee.id", ondelete="CASCADE"), nullable=False),
            sa.Column("contract_no", sa.String(64), nullable=False),
            sa.Column("contract_type", sa.String(24), nullable=False, server_default="fixed_term"),
            sa.Column("start_date", sa.Date(), nullable=False),
            sa.Column("end_date", sa.Date(), nullable=True),
            sa.Column("renewal_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("terminated", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("terminated_date", sa.Date(), nullable=True),
            sa.Column("file_url", sa.String(255), nullable=True),
            sa.Column("remark", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )
        op.create_index("ix_contract_end_date", "contract", ["end_date"])
        op.create_index("ix_contract_employee", "contract", ["employee_id"])

    # 生命周期事件：只增不改，保证历史可追溯（INV-008）
    if "lifecycle_event" not in existing:
        op.create_table(
            "lifecycle_event",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("employee_id", sa.Integer(), sa.ForeignKey("employee.id", ondelete="CASCADE"), nullable=False),
            sa.Column("action", sa.String(24), nullable=False),
            sa.Column("status_before", sa.String(16), nullable=True),
            sa.Column("status_after", sa.String(16), nullable=False),
            sa.Column("effective_date", sa.Date(), nullable=False),
            sa.Column("department_before", sa.Integer(), nullable=True),
            sa.Column("department_after", sa.Integer(), nullable=True),
            sa.Column("position_before", sa.Integer(), nullable=True),
            sa.Column("position_after", sa.Integer(), nullable=True),
            sa.Column("reason", sa.Text(), nullable=True),
            sa.Column("operated_by", sa.Integer(), nullable=True),
            sa.Column("approval_instance_id", sa.Integer(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )
        op.create_index("ix_lifecycle_event_employee", "lifecycle_event", ["employee_id"])
        op.create_index("ix_lifecycle_event_date", "lifecycle_event", ["effective_date"])

    if "transfer_record" not in existing:
        op.create_table(
            "transfer_record",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("employee_id", sa.Integer(), sa.ForeignKey("employee.id", ondelete="CASCADE"), nullable=False),
            sa.Column("effective_date", sa.Date(), nullable=False),
            sa.Column("department_before", sa.Integer(), nullable=True),
            sa.Column("department_after", sa.Integer(), nullable=True),
            sa.Column("position_before", sa.Integer(), nullable=True),
            sa.Column("position_after", sa.Integer(), nullable=True),
            sa.Column("transfer_type", sa.String(24), nullable=False, server_default="transfer"),
            sa.Column("reason", sa.Text(), nullable=True),
            sa.Column("operated_by", sa.Integer(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )

    # 薪资档案：金额 Numeric，年薪逐人配置（用户确认口径）
    if "salary_profile" not in existing:
        op.create_table(
            "salary_profile",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("employee_id", sa.Integer(), sa.ForeignKey("employee.id", ondelete="CASCADE"), nullable=False),
            sa.Column("effective_from", sa.Date(), nullable=False),
            sa.Column("monthly_salary", sa.Numeric(14, 2), nullable=True),
            sa.Column("annual_salary", sa.Numeric(14, 2), nullable=True),
            sa.Column("annual_payout_mode", sa.String(16), nullable=False, server_default="monthly"),
            sa.Column("monthly_payout_ratio", sa.Numeric(5, 4), nullable=False, server_default="1.0"),
            sa.Column("currency", sa.String(8), nullable=False, server_default="CNY"),
            sa.Column("status", sa.String(16), nullable=False, server_default="active"),
            sa.Column("remark", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )
        op.create_index("ix_salary_profile_employee", "salary_profile", ["employee_id"])


def downgrade() -> None:
    existing = _tables()
    for table in (
        "salary_profile", "transfer_record", "lifecycle_event", "contract",
        "personnel_profile", "position",
    ):
        if table in existing:
            op.drop_table(table)
