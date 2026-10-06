"""工资条发放状态规则（纯函数，无 FastAPI 依赖）。

对应 IDEA.md W5「工资条发放」。

设计要点：
- 只有**锁定后**的工资单才能发工资条——草稿金额还会变，
  发出去的条子收不回来，等于对员工说了谎。
- 同一工资单重复发放**幂等**：返回既有发放记录，不重复插入。
  HR 手抖点两次不该产生两条"已发放"。
- 员工确认已读是**单向**的：不能"取消确认"。
  工资条不是通知，确认记录要能当凭证用。

INV：发放记录只增不删——就算工资单作废，发放历史也在
（曾经发过就是发过，审计上必须能查到）。
"""
from __future__ import annotations

from dataclasses import dataclass

from app.services.payroll_state import PayrollStateError

# 发放渠道
CHANNEL_ONSITE = "onsite"

# detail 状态
from app.services.payroll_state import DETAIL_DRAFT, DETAIL_LOCKED, DETAIL_ADJUSTED  # noqa: E402


class PayslipRuleError(PayrollStateError):
    """工资条发放规则错误（继承 PayrollStateError 复用 .message 约定）。"""


def assert_can_issue(detail_status: str) -> None:
    """只有锁定/调整过的工资单才能发工资条。"""
    if detail_status == DETAIL_DRAFT:
        raise PayslipRuleError(
            "该工资单还是草稿（金额可能还会变），不能发放工资条。"
            "请先完成试算确认并锁定工资。"
        )
    if detail_status not in (DETAIL_LOCKED, DETAIL_ADJUSTED):
        raise PayslipRuleError(f"工资单状态「{detail_status}」不允许发放工资条。")


def issue_decision(existing_issued_at) -> tuple[bool, str]:
    """决定本次发放是新建还是幂等返回。

    Returns:
        (already_issued, message)
    """
    if existing_issued_at is not None:
        return True, (
            "该工资条此前已发放，本次未重复发送（幂等）。"
            "员工可在「我的工资条」中随时查看。"
        )
    return False, "工资条已发放，员工登录后即可在「我的工资条」中查看并确认。"
