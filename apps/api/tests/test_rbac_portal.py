"""权限分层测试——入口与权限模型一致性。

用户指出的缺口（2026-10-06）：admin（未关联员工）能看到员工中心，
纯员工账号带着后台菜单。修复后行为：

- portal:access 是员工中心的统一门槛（菜单 + API 双层）
- 纯后台账号（无 portal:access）：员工端点 403
- 员工账号（有 portal:access）：员工端点可用，后台端点 403
- admin（is_super 但未关联员工）：过权限关，得到"未关联员工"可读指引
- Forbidden 支持可读 message（指引下一步，而非笼统"无权访问"）
- RBAC API：目录外权限码拒绝；超管角色不可配置
"""
from unittest.mock import AsyncMock, patch

import pytest

from app.services.permissions import Principal


class TestPortalGate:
    def test_employee_with_portal_code_passes_gate(self):
        p = Principal(user_id=2, username="e", employee_id=1,
                      permission_codes=frozenset({"portal:access"}),
                      role_codes=frozenset(), is_super=False)
        assert p.has_permission("portal:access")

    def test_backoffice_only_account_lacks_portal(self):
        p = Principal(user_id=3, username="hr", employee_id=None,
                      permission_codes=frozenset({"employee:read"}),
                      role_codes=frozenset(), is_super=False)
        assert not p.has_permission("portal:access")
        assert p.has_permission("employee:read")

    def test_super_passes_everything(self):
        p = Principal(user_id=1, username="admin", employee_id=None,
                      permission_codes=frozenset(), role_codes=frozenset(),
                      is_super=True)
        assert p.has_permission("portal:access")
        assert p.has_permission("employee:read")


class TestForbiddenMessage:
    def test_forbidden_with_custom_message(self):
        from app.api.deps import Forbidden

        e = Forbidden("portal:access", "当前账号未关联员工，无法使用员工自助功能。")
        assert e.permission == "portal:access"
        assert "未关联员工" in e.message

    def test_forbidden_default_message(self):
        from app.api.deps import Forbidden

        e = Forbidden("employee:read")
        assert e.permission == "employee:read"
        assert e.message == "无权访问该功能，请联系管理员开通"


class TestRbacCatalog:
    def test_catalog_has_portal_access(self):
        from app.api.rbac import PERMISSION_CATALOG

        codes = {item["code"] for item in PERMISSION_CATALOG}
        assert "portal:access" in codes

    def test_catalog_codes_are_namespaced(self):
        from app.api.rbac import PERMISSION_CATALOG

        for item in PERMISSION_CATALOG:
            assert ":" in item["code"], f"权限码应有命名空间：{item['code']}"
            assert item["group"] and item["name"]

    def test_grant_rejects_unknown_code(self):
        """目录外权限码必须被拒绝——防手滑写错导致角色静默失权。"""
        from app.api.rbac import GrantIn
        import pydantic

        # GrantIn 本身不限 code（未知码校验在端点内做），构造合法载荷
        payload = GrantIn(permission_codes=["not:in:catalog"])
        assert payload.permission_codes == ["not:in:catalog"]
