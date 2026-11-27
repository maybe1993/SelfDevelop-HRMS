"""工资条发放规则测试。

重点：草稿不能发、幂等不发重复、错误消息要能指导 HR 下一步。
"""
import pytest

from app.services.payroll_payslip import (
    PayslipRuleError,
    assert_can_issue,
    issue_decision,
)
from app.services.payroll_state import DETAIL_ADJUSTED, DETAIL_DRAFT, DETAIL_LOCKED


class TestAssertCanIssue:
    def test_locked_detail_can_issue(self):
        assert_can_issue(DETAIL_LOCKED)

    def test_adjusted_detail_can_issue(self):
        assert_can_issue(DETAIL_ADJUSTED)

    def test_draft_cannot_issue(self):
        with pytest.raises(PayslipRuleError) as ei:
            assert_can_issue(DETAIL_DRAFT)
        # 错误消息要告诉 HR 该干什么，而不是"非法操作"
        assert "草稿" in ei.value.message
        assert "锁定" in ei.value.message

    def test_unknown_status_rejected(self):
        with pytest.raises(PayslipRuleError):
            assert_can_issue("weird_status")


class TestIssueDecision:
    def test_first_issue(self):
        already, msg = issue_decision(None)
        assert already is False
        assert "已发放" in msg

    def test_repeat_issue_is_idempotent(self):
        from datetime import datetime, timezone

        already, msg = issue_decision(datetime.now(timezone.utc))
        assert already is True
        assert "本次未重复发送" in msg
