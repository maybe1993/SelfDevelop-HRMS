"""W2 审批流：模板、版本、节点、实例、待办、动作日志、抄送。

Revision ID: 0003_approval_engine
Revises: 0002_system_baseline
Create Date: 2026-10-05
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0003_approval_engine"
down_revision = "0002_system_baseline"
branch_labels = None
depends_on = None


def _existing_tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _existing_indexes(table: str) -> set[str]:
    inspector = sa.inspect(op.get_bind())
    if table not in inspector.get_table_names():
        return set()
    return {i["name"] for i in inspector.get_indexes(table) if i.get("name")}


def _existing_columns(table: str) -> set[str]:
    inspector = sa.inspect(op.get_bind())
    if table not in inspector.get_table_names():
        return set()
    return {c["name"] for c in inspector.get_columns(table)}


def _create_table_if_absent(name: str, *args, **kwargs) -> None:
    if name not in _existing_tables():
        op.create_table(name, *args, **kwargs)


def _create_index_if_absent(name: str, table: str, columns: list[str]) -> None:
    if name not in _existing_indexes(table):
        op.create_index(name, table, columns)


def _add_column_if_absent(table: str, column: sa.Column) -> None:
    if table in _existing_tables() and column.name not in _existing_columns(table):
        op.add_column(table, column)


def upgrade() -> None:
    # 模板：business_type 单列存于模板，故外键先建版本表再建模板可避免循环依赖问题
    # 先建版本（暂不建外键到 template），再用 alter 补
    _create_table_if_absent(
        "flow_template_version",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("template_id", sa.Integer, nullable=True),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("definition", sa.JSON, nullable=False),
        sa.Column("variables", sa.JSON, nullable=False),
        sa.Column("published", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("published_by", sa.Integer, nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("template_id", "version", name="uq_flow_template_version"),
    )

    _create_table_if_absent(
        "flow_template",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("business_type", sa.String(32), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("current_version_id", sa.Integer, nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="draft"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("business_type", name="uq_flow_template_business_type"),
    )

    # 补版本表的 template 外键
    inspector = sa.inspect(op.get_bind())
    fk_names = {fk.get("name") for fk in inspector.get_foreign_keys("flow_template_version")}
    if "fk_flow_template_version_template_id_flow_template" not in fk_names:
        op.create_foreign_key(
            "fk_flow_template_version_template_id_flow_template",
            "flow_template_version", "flow_template", ["template_id"], ["id"],
        )

    _create_table_if_absent(
        "flow_node_def",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("version_id", sa.Integer, nullable=False),
        sa.Column("node_key", sa.String(64), nullable=False),
        sa.Column("node_type", sa.String(16), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("sort_no", sa.Integer, nullable=False, server_default="0"),
        sa.Column("config", sa.JSON, nullable=False),
        sa.UniqueConstraint("version_id", "node_key", name="uq_flow_node_def_version_key"),
        sa.ForeignKeyConstraint(["version_id"], ["flow_template_version.id"], ondelete="CASCADE", name="fk_flow_node_def_version_id_flow_template_version"),
    )
    _create_index_if_absent("ix_flow_node_def_version_id", "flow_node_def", ["version_id"])

    _create_table_if_absent(
        "flow_instance",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("business_type", sa.String(32), nullable=False),
        sa.Column("business_id", sa.String(64), nullable=False),
        sa.Column("template_version_id", sa.Integer, nullable=False),
        sa.Column("applicant_id", sa.Integer, nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="draft"),
        sa.Column("current_node_key", sa.String(64), nullable=True),
        sa.Column("form_snapshot", sa.JSON, nullable=False),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("action_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("reject_strategy", sa.String(32), nullable=False, server_default="to_previous"),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("idempotency_key", name="uq_flow_instance_idempotency_key"),
        sa.ForeignKeyConstraint(["template_version_id"], ["flow_template_version.id"], name="fk_flow_instance_template_version_id_flow_template_version"),
    )
    _create_index_if_absent(
        "ix_flow_instance_business_type_status", "flow_instance", ["business_type", "status"]
    )
    _create_index_if_absent("ix_flow_instance_applicant_id", "flow_instance", ["applicant_id"])

    _create_table_if_absent(
        "flow_node_instance",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("instance_id", sa.BigInteger, nullable=False),
        sa.Column("node_key", sa.String(64), nullable=False),
        sa.Column("node_type", sa.String(16), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("assignee_id", sa.Integer, nullable=False),
        sa.Column("need_all_or", sa.String(8), nullable=False, server_default="all"),
        sa.Column("min_approvals", sa.Integer, nullable=False, server_default="1"),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("approved_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("rejected_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("dedup_key", sa.String(160), nullable=False),
        sa.UniqueConstraint("dedup_key", name="uq_flow_node_instance_dedup_key"),
        sa.ForeignKeyConstraint(["instance_id"], ["flow_instance.id"], ondelete="CASCADE", name="fk_flow_node_instance_instance_id_flow_instance"),
    )
    _create_index_if_absent(
        "ix_flow_node_instance_assignee_status", "flow_node_instance", ["assignee_id", "status"]
    )
    _create_index_if_absent("ix_flow_node_instance_instance_id", "flow_node_instance", ["instance_id"])

    # 动作日志：只追加，无 updated_at
    _create_table_if_absent(
        "flow_action_log",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("instance_id", sa.BigInteger, nullable=False),
        sa.Column("node_instance_id", sa.BigInteger, nullable=True),
        sa.Column("node_key", sa.String(64), nullable=True),
        sa.Column("actor_id", sa.Integer, nullable=False),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column("comment", sa.Text, nullable=True),
        sa.Column("form_snapshot", sa.JSON, nullable=False),
        sa.Column("template_version_id", sa.Integer, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["instance_id"], ["flow_instance.id"], ondelete="CASCADE", name="fk_flow_action_log_instance_id_flow_instance"),
    )
    _create_index_if_absent("ix_flow_action_log_instance_id", "flow_action_log", ["instance_id"])
    _create_index_if_absent("ix_flow_action_log_actor_id", "flow_action_log", ["actor_id"])

    _create_table_if_absent(
        "flow_cc",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("instance_id", sa.BigInteger, nullable=False),
        sa.Column("receiver_id", sa.Integer, nullable=False),
        sa.Column("node_key", sa.String(64), nullable=True),
        sa.Column("is_read", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["instance_id"], ["flow_instance.id"], ondelete="CASCADE", name="fk_flow_cc_instance_id_flow_instance"),
    )
    _create_index_if_absent("ix_flow_cc_receiver_id", "flow_cc", ["receiver_id"])


def downgrade() -> None:
    for table in ("flow_cc", "flow_action_log", "flow_node_instance", "flow_instance"):
        if table in _existing_tables():
            op.drop_table(table)
    if "flow_node_def" in _existing_tables():
        op.drop_table("flow_node_def")
    for table in ("flow_template_version", "flow_template"):
        if table in _existing_tables():
            op.drop_table(table)