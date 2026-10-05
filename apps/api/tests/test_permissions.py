"""权限与数据范围测试。

对应 docs/design/rbac-and-security-design.md，覆盖 INV-040/041/043。
"""
from datetime import datetime, timedelta, timezone

import pytest

from app.services.permissions import (
    SCOPE_COMPANY,
    SCOPE_DEPT,
    SCOPE_DEPT_AND_CHILDREN,
    SCOPE_DEPT_CUSTOM,
    SCOPE_SELF,
    PermissionDenied,
    Principal,
    can_access_employee,
    filter_sensitive_fields,
    is_valid_scope,
    visible_department_ids,
)


def p(scopes=(), perms=(), is_super=False, employee_id=None):
    return Principal(
        user_id=1,
        username="tester",
        employee_id=employee_id,
        permission_codes=frozenset(perms),
        role_codes=frozenset(),
        is_super=is_super,
        scopes=tuple(scopes),
    )


class TestFunctionPermission:
    def test_super_has_all(self):
        assert p(is_super=True).has_permission("anything:at:all") is True

    def test_granted_permission(self):
        assert p(perms=["employee:read"]).has_permission("employee:read") is True

    def test_missing_permission(self):
        assert p().has_permission("employee:read") is False

    def test_require_raises_when_missing(self):
        with pytest.raises(PermissionDenied):
            p().require("employee:delete")

    def test_require_passes_when_present(self):
        p(perms=["employee:delete"]).require("employee:delete")  # 不抛异常


class TestScopeValidation:
    def test_all_known_scopes_valid(self):
        for s in (SCOPE_SELF, SCOPE_DEPT, SCOPE_DEPT_AND_CHILDREN, SCOPE_DEPT_CUSTOM, SCOPE_COMPANY):
            assert is_valid_scope(s) is True

    def test_unknown_scope_invalid(self):
        assert is_valid_scope("universe") is False


class TestVisibleDepartments:
    def test_company_scope_means_no_filter(self):
        """全公司范围返回空集，表示调用方跳过部门过滤。"""
        assert visible_department_ids(p(scopes=[(SCOPE_COMPANY, frozenset())]), 10, frozenset({10, 11})) == frozenset()

    def test_super_sees_all(self):
        assert visible_department_ids(p(is_super=True), 10, frozenset()) == frozenset()

    def test_dept_scope_only_own(self):
        got = visible_department_ids(p(scopes=[(SCOPE_DEPT, frozenset())]), 10, frozenset({10, 11}))
        assert got == frozenset({10})

    def test_dept_and_children_includes_subtree(self):
        got = visible_department_ids(
            p(scopes=[(SCOPE_DEPT_AND_CHILDREN, frozenset())]), 10, frozenset({10, 11, 12})
        )
        assert got == frozenset({10, 11, 12})

    def test_dept_custom_uses_specified_ids(self):
        got = visible_department_ids(p(scopes=[(SCOPE_DEPT_CUSTOM, frozenset({7, 8}))]), 10, frozenset({10}))
        assert got == frozenset({7, 8})

    def test_self_scope_does_not_widen_departments(self):
        got = visible_department_ids(p(scopes=[(SCOPE_SELF, frozenset())]), 10, frozenset({10, 11}))
        assert got == frozenset()

    def test_multiple_roles_take_union(self):
        got = visible_department_ids(
            p(scopes=[(SCOPE_DEPT, frozenset()), (SCOPE_DEPT_CUSTOM, frozenset({99}))]),
            10, frozenset({10, 11}),
        )
        assert got == frozenset({10, 99})

    def test_no_scope_means_nothing_visible(self):
        assert visible_department_ids(p(), 10, frozenset({10})) == frozenset()


class TestEmployeeAccess:
    """INV-041：越权不泄露存在性。"""

    def access(self, principal, target_employee_id, target_department_id,
               own_employee_id=None, own_department_id=10, subtree=frozenset({10, 11})):
        """显式参数，避免 **dict 解包带来的类型推断歧义。"""
        return can_access_employee(
            principal,
            target_employee_id=target_employee_id,
            target_department_id=target_department_id,
            own_employee_id=own_employee_id,
            own_department_id=own_department_id,
            subtree_of=subtree,
        )

    def test_super_allowed(self):
        assert self.access(p(is_super=True), 999, 99) is True

    def test_company_scope_allowed(self):
        assert self.access(p(scopes=[(SCOPE_COMPANY, frozenset())]), 999, 99) is True

    def test_self_always_allowed(self):
        assert self.access(p(), 55, None, own_employee_id=55, subtree=frozenset()) is True

    def test_same_department_allowed(self):
        assert self.access(p(scopes=[(SCOPE_DEPT, frozenset())]), 2, 10) is True

    def test_child_department_allowed_with_subtree_scope(self):
        assert self.access(p(scopes=[(SCOPE_DEPT_AND_CHILDREN, frozenset())]), 3, 11) is True

    def test_other_department_denied(self):
        assert self.access(p(scopes=[(SCOPE_DEPT, frozenset())]), 4, 77) is False

    def test_no_scope_denied(self):
        assert self.access(p(), 4, 10) is False

    def test_company_scope_sees_employee_without_department(self):
        """全公司范围的管理员应能看到尚未分配部门的员工。

        反过来设计会让这类记录对所有人不可见，成为"孤儿数据"，
        比"多看到一条无部门记录"的风险更大。
        """
        assert self.access(p(scopes=[(SCOPE_COMPANY, frozenset())]), 4, None) is True

    def test_dept_scope_denied_when_target_has_no_department(self):
        """部门范围的用户不应看到无部门归属的员工（无法判定其是否属于本部门）。"""
        assert self.access(p(scopes=[(SCOPE_DEPT, frozenset())]), 4, None) is False

    def test_self_scope_denied_for_other_without_department(self):
        assert self.access(p(scopes=[(SCOPE_SELF, frozenset())]), 4, None) is False


class TestFieldMasking:
    """INV-043：敏感字段脱敏。"""

    PAYLOAD = {
        "employee_no": "E0001",
        "name": "张三",
        "base_salary": 30000,
        "net_pay": 25000,
        "id_card": "310101199001011234",
    }

    def test_masked_without_permission(self):
        out = filter_sensitive_fields(self.PAYLOAD, p())
        assert out["base_salary"] == "***"
        assert out["net_pay"] == "***"
        assert out["id_card"] == "***"

    def test_non_sensitive_preserved_when_masked(self):
        out = filter_sensitive_fields(self.PAYLOAD, p())
        assert out["employee_no"] == "E0001"
        assert out["name"] == "张三"

    def test_visible_with_permission(self):
        out = filter_sensitive_fields(self.PAYLOAD, p(perms=["payroll:view_amount"]))
        assert out["base_salary"] == 30000

    def test_super_sees_all(self):
        out = filter_sensitive_fields(self.PAYLOAD, p(is_super=True))
        assert out["net_pay"] == 25000

    def test_none_values_not_masked(self):
        out = filter_sensitive_fields({"base_salary": None}, p())
        assert out["base_salary"] is None

    def test_empty_string_not_masked(self):
        out = filter_sensitive_fields({"base_salary": ""}, p())
        assert out["base_salary"] == ""

    def test_does_not_mutate_input(self):
        src = dict(self.PAYLOAD)
        filter_sensitive_fields(src, p())
        assert src["base_salary"] == 30000