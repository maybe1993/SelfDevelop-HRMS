"""认证依赖：从会话解析当前主体，并做服务端权限判定。

INV-040：权限判定一律服务端；前端隐藏仅为体验。
INV-041：数据权限不足返回 404（不泄露资源存在性）。
"""
from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import get_redis
from app.core.config import get_settings
from app.core.db import get_session
from app.core.session import is_session_expired, load_session
from app.models.system import Employee, Role
from app.services.permissions import Principal, PermissionDenied


class Unauthenticated(Exception):
    """未登录或会话失效。"""

    def __init__(self, message: str = "登录状态已失效，请重新登录") -> None:
        super().__init__(message)
        self.message = message


class Forbidden(Exception):
    """功能权限不足（403）。

    message 可选：给用户可读指引（如"未关联员工"）；
    permission 是权限码（用于审计与前端提示需要开通什么）。
    """

    def __init__(self, permission: str, message: str | None = None) -> None:
        super().__init__(message or permission)
        self.permission = permission
        self.message = message or "无权访问该功能，请联系管理员开通"


class NotFound(Exception):
    """资源不存在或不可见（统一 404，避免泄露存在性）。"""

    def __init__(self, message: str = "资源不存在或无权访问") -> None:
        super().__init__(message)
        self.message = message


async def _department_read_scope(db: AsyncSession, principal: Principal):
    """部门调动不会让登录失效。使用当前部门和员工编号核对本次读取范围。"""
    from app.services.permissions import (
        SCOPE_COMPANY, SCOPE_DEPT, SCOPE_DEPT_AND_CHILDREN, SCOPE_DEPT_CUSTOM, visible_department_ids,
    )

    scopes = principal.scope_map()
    if (principal.is_super or SCOPE_COMPANY in scopes
            or not scopes.keys() & {SCOPE_DEPT, SCOPE_DEPT_AND_CHILDREN, SCOPE_DEPT_CUSTOM}):
        return None
    # 直接读列，避免用到查询期间已载入的员工对象。
    own = None
    if principal.employee_id is not None and (SCOPE_DEPT in scopes or SCOPE_DEPT_AND_CHILDREN in scopes):
        own = await db.scalar(select(Employee.department_id).where(Employee.id == principal.employee_id))
    subtree = (await load_subtree_department_ids(db, own)
               if SCOPE_DEPT_AND_CHILDREN in scopes else frozenset())
    departments = visible_department_ids(principal, own, subtree)
    members = frozenset(await db.scalars(
        select(Employee.id).where(Employee.department_id.in_(departments))
    )) if departments else frozenset()
    return departments, members


async def _principal_session(
    request: Request, db: AsyncSession = Depends(get_session),
) -> AsyncIterator[AsyncSession]:
    """读取可能在查资料时等待。发回结果前复查登录，沿用本次查询的连接。"""
    yield db
    if request.method in {"GET", "HEAD"}:
        # 改权会更新账号版本，退出只清除登录。两者都要核对，且不能在等待时锁住账号。
        from app.core.login_access import current_login
        before = getattr(request.state, "department_read_scope", None)
        if before is not None:
            principal, original = before
            latest = await _department_read_scope(db, principal)
        await current_login(request, db)
        if before is not None and latest != original:
            # 查询可能已拼入旧明细。整次作废，让用户按变更后的人员范围重查。
            raise NotFound("负责的人员范围已变化，请刷新后重新查询。")


async def get_current_principal(request: Request, db: AsyncSession = Depends(_principal_session)) -> Principal:
    """从会话 Cookie 解析当前主体。

    未登录/会话过期/会话数据损坏 → Unauthenticated。
    """
    from app.core.login_access import current_login
    sess, _ = await current_login(request, db)
    from app.services.field_visibility import policy_pairs

    principal = Principal(
        user_id=sess["user_id"],
        username=sess.get("username", ""),
        employee_id=sess.get("employee_id"),
        permission_codes=frozenset(sess.get("permission_codes", [])),
        role_codes=frozenset(sess.get("role_codes", [])),
        is_super=bool(sess.get("is_super", False)),
        scopes=tuple(
            (scope, frozenset(ids)) for scope, ids in (sess.get("scopes") or {}).items()
        ),
        field_visibility=policy_pairs(sess.get('field_visibility', {})),
        session_version=sess['session_version'],
    )
    if request.method in {"GET", "HEAD"} and not hasattr(request.state, "department_read_scope"):
        original = await _department_read_scope(db, principal)
        if original is not None:
            request.state.department_read_scope = (principal, original)
    return principal


CurrentPrincipal = Annotated[Principal, Depends(get_current_principal)]
DbSession = Annotated[AsyncSession, Depends(get_session)]


def require(permission: str):
    """生成依赖：要求具备指定功能权限，否则 403。"""

    async def _dep(principal: CurrentPrincipal) -> Principal:
        if not principal.has_permission(permission):
            raise Forbidden(permission)
        return principal

    return Depends(_dep)


async def load_employee_context(
    db: AsyncSession, principal: Principal
) -> tuple[int | None, int | None]:
    """取当前用户的 employee_id 与 department_id（用于数据范围计算）。"""
    if principal.employee_id is None:
        return None, None
    emp = await db.get(Employee, principal.employee_id)
    if emp is None:
        return principal.employee_id, None
    return emp.id, emp.department_id


async def load_subtree_department_ids(
    db: AsyncSession, root_department_id: int | None
) -> frozenset[int]:
    """用递归 CTE 取"本部门及所有下级"的部门 id 集合。

    一次查询取整棵子树，避免 N+1。
    """
    from sqlalchemy import text

    if root_department_id is None:
        return frozenset()
    rows = await db.execute(
        text(
            """
            WITH RECURSIVE subtree AS (
                SELECT id FROM department WHERE id = :root
                UNION
                SELECT d.id FROM department d JOIN subtree s ON d.parent_id = s.id
            )
            SELECT id FROM subtree
            """
        ),
        {"root": root_department_id},
    )
    return frozenset(row[0] for row in rows)


async def visible_departments(
    db: AsyncSession, principal: Principal
) -> frozenset[int] | None:
    """计算当前用户可见的部门集合。

    返回 None 表示"不限制"（全公司或超级管理员），调用方应跳过部门过滤。
    """
    from app.services.permissions import SCOPE_COMPANY, visible_department_ids

    if principal.is_super:
        return None
    scope_map = principal.scope_map()
    if SCOPE_COMPANY in scope_map:
        return None

    _, own_dept = await load_employee_context(db, principal)
    subtree = await load_subtree_department_ids(db, own_dept)
    visible = visible_department_ids(principal, own_dept, subtree)
    # 公司范围已在上面返回 None；此处若为空集表示无任何部门可见
    return visible
