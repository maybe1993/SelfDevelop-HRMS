"""审批运行时状态机（纯逻辑，不依赖数据库）。

对应 docs/design/approval-engine.md §5。

状态：
    DRAFT 草稿 → PENDING 审批中 → APPROVED 已通过 / REJECTED 已驳回
                              → WITHDRAWN 已撤回 / TERMINATED 已终止

设计约束：
- 非法迁移必须抛错，绝不静默（避免流程进入不可能状态）
- 驳回策略由配置决定（退上一节点 / 退发起人）
- 撤回仅在尚未产生审批动作时允许；终止由管理员执行
"""
from __future__ import annotations

from dataclasses import dataclass, field

# --- 状态 ---
DRAFT = "draft"
PENDING = "pending"
APPROVED = "approved"
REJECTED = "rejected"
WITHDRAWN = "withdrawn"
TERMINATED = "terminated"

ALL_STATUSES = frozenset({DRAFT, PENDING, APPROVED, REJECTED, WITHDRAWN, TERMINATED})

# --- 动作 ---
SUBMIT = "submit"
APPROVE = "approve"
REJECT = "reject"
WITHDRAW = "withdraw"
TERMINATE = "terminate"

# --- 驳回策略 ---
REJECT_TO_PREVIOUS = "to_previous"
REJECT_TO_APPLICANT = "to_applicant"

# 合法迁移表：状态 → {动作: 目标状态}
_TRANSITIONS: dict[str, dict[str, str]] = {
    DRAFT: {
        SUBMIT: PENDING,
    },
    PENDING: {
        APPROVE: PENDING,      # 通过当前节点，进入下一节点（仍为 PENDING）
        REJECT: REJECTED,      # 实际去向由 reject_strategy 二次决定
        WITHDRAW: WITHDRAWN,
        TERMINATE: TERMINATED,
    },
}


class InvalidTransition(Exception):
    """非法状态迁移（如已批准的流程再次提交）。"""


@dataclass
class ApprovalInstance:
    """流程实例的运行时状态。"""

    instance_id: int
    business_type: str
    status: str = DRAFT
    current_node_id: str | None = None
    template_version: int | None = None
    # 已产生的审批动作数：撤回需要它为 0
    action_count: int = 0
    reject_strategy: str = REJECT_TO_PREVIOUS
    actions: list[dict] = field(default_factory=list)

    def can(self, action: str) -> bool:
        return action in _TRANSITIONS.get(self.status, {})

    def apply(self, action: str, *, actor_id: int, node_id: str | None = None,
              comment: str = "") -> str:
        """执行动作，返回新状态。非法迁移抛 InvalidTransition。"""
        target = _TRANSITIONS.get(self.status, {}).get(action)
        if target is None:
            raise InvalidTransition(f"状态 {self.status} 下不允许动作 {action}")

        # 撤回仅在尚未有人审批时允许（INV-031）
        if action == WITHDRAW and self.action_count > 0:
            raise InvalidTransition("已有审批动作，不能撤回（可由管理员终止）")

        # 驳回去向由策略决定
        if action == REJECT:
            target = REJECTED

        self.status = target
        if action in (APPROVE, REJECT):
            self.action_count += 1
        if node_id is not None:
            self.current_node_id = node_id

        self.actions.append({
            "action": action,
            "actor_id": actor_id,
            "node_id": node_id,
            "comment": comment,
        })
        return self.status

    def reject_destination(self) -> str:
        """驳回后的去向：回到发起人或退回上一节点。"""
        return (
            "applicant"
            if self.reject_strategy == REJECT_TO_APPLICANT
            else "previous_node"
        )

    def is_final(self) -> bool:
        return self.status in (APPROVED, REJECTED, WITHDRAWN, TERMINATED)


def is_final_status(status: str) -> bool:
    return status in (APPROVED, REJECTED, WITHDRAWN, TERMINATED)


def can_transition(src: str, action: str) -> bool:
    """判断某状态下能否执行某动作（用于接口预校验，避免非法请求打到数据库）。"""
    return action in _TRANSITIONS.get(src, {})


def next_status(src: str, action: str) -> str | None:
    """返回迁移后的状态；非法则返回 None。"""
    return _TRANSITIONS.get(src, {}).get(action)