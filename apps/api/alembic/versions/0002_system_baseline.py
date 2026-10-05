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

    op.create_index("ix_department_parent_id", "department", ["parent_id"])

    op.create_table(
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

    op.create_table(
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
    op.create_index("ix_employee_department_id", "employee", ["department_id"])
    op.create_index("ix_employee_manager_id", "employee", ["manager_id"])
    op.create_index("ix_employee_status", "employee", ["status"])

    # --- 账号 ---
    op.add_column(
        "app_user",
        sa.Column("must_change_password", sa.Boolean, nullable=False, server_default=sa.true()),
    )
    op.add_column("app_user", sa.Column("failed_attempts", sa.Integer, nullable=False, server_default="0"))
    op.add_column("app_user", sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True))
    op.add_column("app_user", sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("app_user", sa.Column("employee_id", sa.Integer, nullable=True))
    op.create_foreign_key(
        "fk_app_user_employee_id_employee", "app_user", "employee", ["employee_id"], ["id"]
    )
    op.create_index("ix_app_user_employee_id", "app_user", ["employee_id"])

    # --- 角色权限 ---
    op.create_table(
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

    op.create_table(
        "permission",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("module", sa.String(32), nullable=False),
        sa.Column("description", sa.String(255), nullable=True),
        sa.UniqueConstraint("code", name="uq_permission_code"),
    )

    op.create_table(
        "role_permission",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("role_id", sa.Integer, nullable=False),
        sa.Column("permission_id", sa.Integer, nullable=False),
        sa.UniqueConstraint("role_id", "permission_id", name="uq_role_permission"),
        sa.ForeignKeyConstraint(["role_id"], ["role.id"], ondelete="CASCADE", name="fk_role_permission_role_id_role"),
        sa.ForeignKeyConstraint(["permission_id"], ["permission.id"], ondelete="CASCADE", name="fk_role_permission_permission_id_permission"),
    )

    op.create_table(
        "user_role",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("user_id", sa.Integer, nullable=False),
        sa.Column("role_id", sa.Integer, nullable=False),
        sa.UniqueConstraint("user_id", "role_id", name="uq_user_role"),
        sa.ForeignKeyConstraint(["user_id"], ["app_user.id"], ondelete="CASCADE", name="fk_user_role_user_id_app_user"),
        sa.ForeignKeyConstraint(["role_id"], ["role.id"], ondelete="CASCADE", name="fk_user_role_role_id_role"),
    )

    op.create_table(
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
    op.create_index("ix_data_scope_rule_role_id", "data_scope_rule", ["role_id"])


def downgrade() -> None:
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