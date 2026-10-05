"""W1 系统基座：认证、组织、角色权限表。

Revision ID: 0002_system_baseline
Revises: 0001_baseline
Create Date: 2026-10-05
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0002_system_baseline"
down_revision = "0001_baseline"
branch_labels = None
depends_on = None


def _existing_columns(table: str) -> set[str]:
    """读取表当前已有列名，用于幂等判断。"""
    inspector = sa.inspect(op.get_bind())
    if table not in inspector.get_table_names():
        return set()
    return {c["name"] for c in inspector.get_columns(table)}


def _existing_indexes(table: str) -> set[str]:
    """读取表当前已有索引名，用于幂等判断。"""
    inspector = sa.inspect(op.get_bind())
    if table not in inspector.get_table_names():
        return set()
    return {i["name"] for i in inspector.get_indexes(table) if i.get("name")}


def _existing_tables() -> set[str]:
    """读取当前已存在的表名。"""
    return set(sa.inspect(op.get_bind()).get_table_names())


def _create_table_if_absent(name: str, *args, **kwargs) -> None:
    """仅在表不存在时创建。

    0001 曾被部分应用（手工建表），本迁移重跑时表可能已存在，
    直接 create_table 会报 DuplicateTable。
    """
    if name not in _existing_tables():
        op.create_table(name, *args, **kwargs)


def _create_index_if_absent(name: str, table: str, columns: list[str]) -> None:
    """仅在索引不存在时创建。

    服务器实测踩坑：0001 曾被部分应用，索引已存在，
    直接 create_index 会报 DuplicateTable 并中断整批迁移。
    """
    if name not in _existing_indexes(table):
        op.create_index(name, table, columns)


def upgrade() -> None:
    # --- 组织架构 ---
    # 注意：sort_no / path / level 已由 0001_baseline 创建，
    # 此处不得重复 add_column（否则 DuplicateColumn，服务器实测踩过）。
    #
    # 幂等保护：0001 曾被部分应用过（手工建表），列可能已存在。
    # 先探测再加，避免 DuplicateColumn 直接中断整批迁移。
    existing = _existing_columns("department")
    for col, ddl in (
        ("sort_no", sa.Column("sort_no", sa.Integer, nullable=False, server_default="0")),
        ("path", sa.Column("path", sa.String(512), nullable=True)),
        ("level", sa.Column("level", sa.Integer, nullable=False, server_default="1")),
    ):
        if col not in existing:
            op.add_column("department", ddl)

    _create_index_if_absent("ix_department_parent_id", "department", ["parent_id"])

    _create_table_if_absent(
        "position",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("code", sa.String(32), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("department_id", sa.Integer, nullable=True),
        sa.Column("level", sa.Integer, nullable=False, server_default="1"),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("code", name="uq_position_code"),
        sa.ForeignKeyConstraint(["department_id"], ["department.id"], name="fk_position_department_id_department"),
    )

    _create_table_if_absent(
        "employee",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("employee_no", sa.String(32), nullable=False),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("department_id", sa.Integer, nullable=True),
        sa.Column("position_id", sa.Integer, nullable=True),
        sa.Column("manager_id", sa.Integer, nullable=True),
        sa.Column("hire_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("leave_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="probation"),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("employee_no", name="uq_employee_employee_no"),
        sa.ForeignKeyConstraint(["department_id"], ["department.id"], name="fk_employee_department_id_department"),
        sa.ForeignKeyConstraint(["position_id"], ["position.id"], name="fk_employee_position_id_position"),
        sa.ForeignKeyConstraint(["manager_id"], ["employee.id"], name="fk_employee_manager_id_employee"),
    )
    _create_index_if_absent("ix_employee_department_id", "employee", ["department_id"])
    _create_index_if_absent("ix_employee_manager_id", "employee", ["manager_id"])
    _create_index_if_absent("ix_employee_status", "employee", ["status"])

    # --- 账号 ---
    user_cols = _existing_columns("app_user")
    for col, ddl in (
        ("must_change_password", sa.Column("must_change_password", sa.Boolean, nullable=False, server_default=sa.true())),
        ("failed_attempts", sa.Column("failed_attempts", sa.Integer, nullable=False, server_default="0")),
        ("locked_until", sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True)),
        ("last_login_at", sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True)),
        ("employee_id", sa.Column("employee_id", sa.Integer, nullable=True)),
    ):
        if col not in user_cols:
            op.add_column("app_user", ddl)
    if "fk_app_user_employee_id_employee" not in {
        fk.get("name") for fk in sa.inspect(op.get_bind()).get_foreign_keys("app_user")
    }:
        op.create_foreign_key(
            "fk_app_user_employee_id_employee", "app_user", "employee", ["employee_id"], ["id"]
        )
    _create_index_if_absent("ix_app_user_employee_id", "app_user", ["employee_id"])

    # --- 角色权限 ---
    _create_table_if_absent(
        "role",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("description", sa.String(255), nullable=True),
        sa.Column("is_super", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("code", name="uq_role_code"),
    )

    _create_table_if_absent(
        "permission",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("module", sa.String(32), nullable=False),
        sa.Column("description", sa.String(255), nullable=True),
        sa.UniqueConstraint("code", name="uq_permission_code"),
    )

    _create_table_if_absent(
        "role_permission",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("role_id", sa.Integer, nullable=False),
        sa.Column("permission_id", sa.Integer, nullable=False),
        sa.UniqueConstraint("role_id", "permission_id", name="uq_role_permission"),
        sa.ForeignKeyConstraint(["role_id"], ["role.id"], ondelete="CASCADE", name="fk_role_permission_role_id_role"),
        sa.ForeignKeyConstraint(["permission_id"], ["permission.id"], ondelete="CASCADE", name="fk_role_permission_permission_id_permission"),
    )

    _create_table_if_absent(
        "user_role",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("user_id", sa.Integer, nullable=False),
        sa.Column("role_id", sa.Integer, nullable=False),
        sa.UniqueConstraint("user_id", "role_id", name="uq_user_role"),
        sa.ForeignKeyConstraint(["user_id"], ["app_user.id"], ondelete="CASCADE", name="fk_user_role_user_id_app_user"),
        sa.ForeignKeyConstraint(["role_id"], ["role.id"], ondelete="CASCADE", name="fk_user_role_role_id_role"),
    )

    _create_table_if_absent(
        "data_scope_rule",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("role_id", sa.Integer, nullable=False),
        sa.Column("scope_type", sa.String(32), nullable=False, server_default="self"),
        sa.Column("target_department_id", sa.Integer, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["role_id"], ["role.id"], ondelete="CASCADE", name="fk_data_scope_rule_role_id_role"),
        sa.ForeignKeyConstraint(["target_department_id"], ["department.id"], ondelete="CASCADE", name="fk_data_scope_rule_target_department_id_department"),
    )
    _create_index_if_absent("ix_data_scope_rule_role_id", "data_scope_rule", ["role_id"])


def downgrade() -> None:
    if "ix_data_scope_rule_role_id" in _existing_indexes("data_scope_rule"):
        op.drop_index("ix_data_scope_rule_role_id", "data_scope_rule")
    op.drop_table("data_scope_rule")
    op.drop_table("user_role")
    op.drop_table("role_permission")
    op.drop_table("permission")
    op.drop_table("role")
    op.drop_column("app_user", "last_login_at")
    op.drop_column("app_user", "locked_until")
    op.drop_column("app_user", "failed_attempts")
    op.drop_column("app_user", "must_change_password")
    op.drop_column("app_user", "employee_id")
    op.drop_table("employee")
    op.drop_table("position")
    op.drop_index("ix_department_parent_id", "department")