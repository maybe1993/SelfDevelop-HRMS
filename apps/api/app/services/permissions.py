"""权限判定（服务端权威）。

INV-040：判定一律服务端；前端隐藏仅为体验。
INV-041：越权返回 404 不泄露资源存在性。

本模块只做**判定与范围计算**，不含 FastAPI 依赖，便于纯逻辑测试。
"""
from __future__ import annotations

from dataclasses import dataclass, field

OVERTIME_RULE_MANAGE = 'attendance:overtime_rule_manage'
SCHEDULE_APPROVAL_MANAGE = 'attendance:schedule_approval_manage'

# 数据范围枚举
SCOPE_SELF = "self"
SCOPE_DEPT = "dept"
SCOPE_DEPT_AND_CHILDREN = "dept_and_children"
SCOPE_DEPT_CUSTOM = "dept_custom"
SCOPE_COMPANY = "company"

VALID_SCOPES = frozenset(
    {SCOPE_SELF, SCOPE_DEPT, SCOPE_DEPT_AND_CHILDREN, SCOPE_DEPT_CUSTOM, SCOPE_COMPANY}
)


class PermissionDenied(Exception):
    """功能权限不足。

    注意：功能权限不足返回 403；数据权限不足由 API 层转 404（不泄露存在性）。
    """


@dataclass(frozen=True)
class Principal:
    """当前请求主体。"""

    user_id: int
    username: str
    employee_id: int | None
    permission_codes: frozenset[str] = field(default_factory=frozenset)
    role_codes: frozenset[str] = field(default_factory=frozenset)
    is_super: bool = False
    # 数据范围：scope_type -> 部门 id 集合（self/dept 时为目标部门）
    scopes: tuple[tuple[str, frozenset[int]], ...] = ()
    field_visibility: tuple[tuple[str, str, str], ...] = ()
    # 实际登录请求带版本；纯判定用的受信任主体可不带。
    session_version: int | None = None

    def has_permission(self, code: str) -> bool:
        if self.is_super:
            return True
        return code in self.permission_codes

    def require(self, code: str) -> None:
        if not self.has_permission(code):
            raise PermissionDenied(code)

    def scope_map(self) -> dict[str, frozenset[int]]:
        return {scope: ids for scope, ids in self.scopes}


def is_valid_scope(scope: str) -> bool:
    return scope in VALID_SCOPES


def visible_department_ids(
    principal: Principal,
    own_department_id: int | None,
    subtree_of: frozenset[int],
) -> frozenset[int]:
    """计算可见部门集合。

    规则（多角色取**并集**，权限只增不减）：
    - company        → 不限制（返回空集表示"全部"，由调用方跳过过滤）
    - dept_custom    → 规则中指定的部门集合
    - dept_and_children → 本部门 + 子树
    - dept           → 仅本部门
    - self           → 不因部门可见性放宽（员工身份只看自己）

    subtree_of: 预先算好的"本部门及下级"集合（由调用方用递归 CTE 查好）。
    """
    if principal.is_super:
        return frozenset()

    visible: set[int] = set()
    for scope, ids in principal.scopes:
        if scope == SCOPE_COMPANY:
            return frozenset()  # 全公司，不做部门过滤
        if scope == SCOPE_DEPT_CUSTOM:
            visible |= set(ids)
        elif scope == SCOPE_DEPT_AND_CHILDREN:
            if own_department_id is not None:
                visible.add(own_department_id)
                visible |= set(subtree_of)
        elif scope == SCOPE_DEPT:
            if own_department_id is not None:
                visible.add(own_department_id)
        # SCOPE_SELF 不放宽部门范围
    return frozenset(visible)


def can_access_employee(
    principal: Principal,
    *,
    target_employee_id: int,
    target_department_id: int | None,
    own_employee_id: int | None,
    own_department_id: int | None,
    subtree_of: frozenset[int],
) -> bool:
    """能否查看/操作某员工。

    判定顺序（见 docs/design/rbac-and-security-design.md §4.4）：
    1. 超级管理员 → 允许
    2. 数据范围含 company → 允许
    3. 本人 → 允许（员工身份自助）
    4. 目标部门在可见集合内 → 允许
    5. 否则拒绝（API 层返回 404）
    """
    if principal.is_super:
        return True

    scopes = principal.scope_map()
    if SCOPE_COMPANY in scopes:
        return True

    # 本人始终可访问自己（员工自助场景）
    if own_employee_id is not None and target_employee_id == own_employee_id:
        return True

    if target_department_id is None:
        return False

    visible = visible_department_ids(principal, own_department_id, subtree_of)
    return target_department_id in visible


def filter_sensitive_fields(
    data: dict,
    principal: Principal,
    *,
    amount_permission: str = "payroll:view_amount",
) -> dict:
    """字段级脱敏（INV-040 / INV-043）。

    无金额查看权限时，所有金额类字段一律替换为 "***"。
    只做**展示层**脱敏；导出另有独立权限控制。
    """
    if principal.has_permission(amount_permission):
        return dict(data)

    sensitive = {
        "gross_pay", "net_pay", "salary", "base_salary", "position_salary",
        "amount", "si_base", "hf_base", "tax", "bank_account", "id_card",
    }
    return {
        k: ("***" if k in sensitive and v not in (None, "") else v)
        for k, v in data.items()
    }

def scopes_for_roles(roles, rules) -> dict[str, list[int]]:
    """角色页面的选择为权威；历史规则仅提供指定部门的明细。"""
    merged: dict[str, set[int]] = {}
    for role in roles:
        if role.status != 'active':
            continue
        scope = role.data_scope_type if role.data_scope_type in VALID_SCOPES else SCOPE_SELF
        targets = merged.setdefault(scope, set())
        if scope == SCOPE_DEPT_CUSTOM:
            targets.update(r.target_department_id for r in rules
                           if r.role_id == role.id and r.scope_type == SCOPE_DEPT_CUSTOM and r.target_department_id is not None)
    return {scope: sorted(ids) for scope, ids in merged.items()}
