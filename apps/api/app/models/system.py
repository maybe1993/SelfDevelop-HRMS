"""W1 系统基座：认证、组织、角色权限模型。

金额/精度规则见 docs/design/domain-model-and-workflow.md。
敏感字段（证件号、银行号）不在此表，明细见 employee_profile（后续波次）。
"""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin


class Department(Base, TimestampMixin):
    """部门（组织架构树）。

    INV-001：不得成环 —— 由 service 层在移动/改父节点时校验。
    path 存物化路径（如 /1/4/9/），便于一次查询取整棵子树。
    """

    __tablename__ = "department"
    __table_args__ = (
        UniqueConstraint("code", name="uq_department_code"),
        Index("ix_department_parent_id", "parent_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("department.id", ondelete="RESTRICT"), nullable=True
    )
    leader_employee_id: Mapped[int | None] = mapped_column(
        ForeignKey("employee.id", name="fk_department_leader_employee", use_alter=True, ondelete="SET NULL"),
        nullable=True,
    )
    path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    level: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    sort_no: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="active", server_default="active"
    )

    children: Mapped[list["Department"]] = relationship(
        back_populates="parent", remote_side=[id], viewonly=True
    )
    parent: Mapped["Department | None"] = relationship(
        back_populates="children", remote_side=[parent_id], viewonly=True
    )


class Position(Base, TimestampMixin):
    """岗位。"""

    __tablename__ = "position"
    __table_args__ = (UniqueConstraint("code", name="uq_position_code"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    department_id: Mapped[int | None] = mapped_column(
        ForeignKey("department.id", ondelete="SET NULL"), nullable=True
    )
    level: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="active", server_default="active"
    )


class Employee(Base, TimestampMixin):
    """员工（人事主数据唯一归属，其他模块只读引用）。

    INV-002：同一时间仅一个有效主部门（用 status 与 hire/leave 日期表达）。
    INV-003：工号唯一。
    """

    __tablename__ = "employee"
    __table_args__ = (
        UniqueConstraint("employee_no", name="uq_employee_employee_no"),
        Index("ix_employee_department_id", "department_id"),
        Index("ix_employee_manager_id", "manager_id"),
        Index("ix_employee_status", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_no: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    department_id: Mapped[int | None] = mapped_column(
        ForeignKey("department.id", ondelete="SET NULL"), nullable=True
    )
    position_id: Mapped[int | None] = mapped_column(
        ForeignKey("position.id", ondelete="SET NULL"), nullable=True
    )
    manager_id: Mapped[int | None] = mapped_column(
        ForeignKey("employee.id", ondelete="SET NULL"),
        nullable=True,
        comment="直属上级",
    )
    hire_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_pay_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    leave_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="probation", server_default="probation",
        comment="probation/active/left",
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")


class User(Base, TimestampMixin):
    """登录账号。

    账号与员工分离：允许 HR 建账号但暂不关联员工（如外包、系统账号）。
    首次登录必须改密（must_change_password）。
    display_name 为登录后的显示名（通常回填员工姓名），与花名册对应。
    """

    __tablename__ = "app_user"
    __table_args__ = (
        UniqueConstraint("username", name="uq_app_user_username"),
        Index("ix_app_user_employee_id", "employee_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    employee_id: Mapped[int | None] = mapped_column(
        ForeignKey("employee.id", ondelete="SET NULL"), nullable=True
    )
    session_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    must_change_password: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="1"
    )
    failed_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0", comment="登录失败计数"
    )
    locked_until = mapped_column(DateTime(timezone=True), nullable=True)
    last_login_at = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="active", server_default="active"
    )


class Role(Base, TimestampMixin):
    """角色。"""

    __tablename__ = "role"
    __table_args__ = (UniqueConstraint("code", name="uq_role_code"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str | None] = mapped_column(String(255), nullable=True)
    field_visibility: Mapped[dict] = mapped_column(
        JSON(none_as_null=True), nullable=False, default=dict, server_default="{}",
        comment="按内容与业务入口明确设置显示方式；新角色默认隐藏",
    )
    is_super: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0",
        comment="超级管理员：拥有全部权限，但高危操作仍记审计",
    )
    # 角色级数据范围（数据权限）：company 全公司 / dept 本部门 / ... 默认全公司
    data_scope_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="company", server_default="company",
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="active", server_default="active"
    )


class Permission(Base):
    """权限项（功能权限的最小单位）。命名：模块:资源:动作。"""

    __tablename__ = "permission"
    __table_args__ = (UniqueConstraint("code", name="uq_permission_code"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    module: Mapped[str] = mapped_column(String(32), nullable=False)
    description: Mapped[str | None] = mapped_column(String(255), nullable=True)


class RolePermission(Base):
    """角色-权限关联。"""

    __tablename__ = "role_permission"
    __table_args__ = (
        UniqueConstraint("role_id", "permission_id", name="uq_role_permission"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    role_id: Mapped[int] = mapped_column(ForeignKey("role.id", ondelete="CASCADE"), nullable=False)
    permission_id: Mapped[int] = mapped_column(
        ForeignKey("permission.id", ondelete="CASCADE"), nullable=False
    )


class UserRole(Base):
    """用户-角色关联（一个用户可有多个角色，权限取并集）。"""

    __tablename__ = "user_role"
    __table_args__ = (UniqueConstraint("user_id", "role_id", name="uq_user_role"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False)
    role_id: Mapped[int] = mapped_column(ForeignKey("role.id", ondelete="CASCADE"), nullable=False)


class DataScopeRule(Base, TimestampMixin):
    """数据权限规则。

    scope_type: self / dept / dept_and_children / dept_custom / company
    INV-040：判定一律服务端；前端隐藏仅为体验。
    """

    __tablename__ = "data_scope_rule"
    __table_args__ = (Index("ix_data_scope_rule_role_id", "role_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    role_id: Mapped[int] = mapped_column(ForeignKey("role.id", ondelete="CASCADE"), nullable=False)
    scope_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="self", server_default="self"
    )
    target_department_id: Mapped[int | None] = mapped_column(
        ForeignKey("department.id", ondelete="CASCADE"), nullable=True,
        comment="scope_type=dept_custom 时指定",
    )
