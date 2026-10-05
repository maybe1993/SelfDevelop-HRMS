"""日志脱敏测试。

对应设计文档 docs/design/rbac-and-security-design.md §9：
日志禁止记录口令、完整证件号、完整银行号、完整金额。
"""
from app.core.logging import redact


class TestRedact:
    def test_masks_password(self):
        assert redact({"password": "hunter2"})["password"] == "***"

    def test_masks_token_and_secret(self):
        r = redact({"token": "abc", "api_key": "k", "secret": "s"})
        assert r == {"token": "***", "api_key": "***", "secret": "***"}

    def test_masks_bank_account(self):
        assert redact({"bank_account": "6222020000000000"})["bank_account"] == "***"

    def test_masks_amounts(self):
        r = redact({"salary": 30000, "net_pay": 25000, "amount": 999})
        assert r["salary"] == "***"
        assert r["net_pay"] == "***"
        assert r["amount"] == "***"

    def test_masks_id_card_fully(self):
        """id_card 属强敏感键：整体掩码为 ***，不做部分保留。

        注意：这与"部分掩码"分支不同——只有当证件号出现在**非敏感键名**下
        （例如 employee.identity 字段）时才走部分掩码逻辑。
        """
        out = redact({"id_card": "310101199001011234"})["id_card"]
        assert out == "***"
        assert "31010119900101" not in out

    def test_partial_masks_id_under_non_sensitive_key(self):
        """证件号出现在非敏感键名下时，走部分掩码（保留首尾，中间 *）。"""
        out = redact({"note": "310101199001011234"})["note"]
        assert out.startswith("3") and out.endswith("4")
        assert "31010119900101" not in out
        assert "*" in out

    def test_partial_masks_id_with_trailing_x(self):
        out = redact({"raw": "31010119900101123X"})["raw"]
        assert out.startswith("3") and out.endswith("X")
        assert "31010119900101" not in out

    def test_nested_dict(self):
        r = redact({"outer": {"password": "p", "name": "张三"}})
        assert r["outer"]["password"] == "***"
        assert r["outer"]["name"] == "张三"  # 非敏感字段保留

    def test_list_of_dicts(self):
        r = redact({"users": [{"password": "a"}, {"password": "b"}]})
        assert all(u["password"] == "***" for u in r["users"])

    def test_key_case_insensitive(self):
        assert redact({"PassWord": "x"})["PassWord"] == "***"
        # 大写强敏感键同样完全掩码（服务器实测确认）
        assert redact({"ID_CARD": "310101199001011234"})["ID_CARD"] == "***"

    def test_keeps_non_sensitive(self):
        r = redact({"employee_no": "E0001", "status": "active"})
        assert r == {"employee_no": "E0001", "status": "active"}

    def test_does_not_corrupt_structure(self):
        src = {"a": 1, "b": {"password": "x"}, "c": [1, 2]}
        assert set(redact(src)) == {"a", "b", "c"}