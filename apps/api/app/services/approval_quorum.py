"""会签/或签判定与审批人解析（纯逻辑）。

对应 docs/design/approval-engine.md §6 / §3.2。

关键规则：
- 会签全部通过（need_all_or = all）
- 或签任一通过（any）
- 计数会签：达到 min_approvals 即通过（need_all_or = count）
- 同一审批人多次动作只计一次（同意后改意见不重复计数）
- 审批人离职/不存在时向上升级；仍无解则报错，**不静默跳过**
"""
from __future__ import annotations

from dataclasses import dataclass

MODE_ALL = "all"
MODE_ANY = "any"
MODE_COUNT = "count"

VALID_MODES = frozenset({MODE_ALL, MODE_ANY, MODE_COUNT})


@dataclass(frozen=True)
class ApprovalRecord:
    """一条审批记录。"""

    approver_id: int
    decision: str  # approve / reject


APPROVE = "approve"
REJECT = "reject"


class ApprovalRuleError(Exception):
    """审批规则配置或解析错误。"""


def unique_approver_ids(approver_ids: list[int]) -> list[int]:
    """去重且保持顺序（同一审批人只出现一次）。"""
    seen: set[int] = set()
    result: list[int] = []
    for aid in approver_ids:
        if aid not in seen:
            seen.add(aid)
            result.append(aid)
    return result


def evaluate_approval(
    *,
    need_all_or: str,
    approver_ids: list[int],
    records: list[ApprovalRecord],
    min_approvals: int = 1,
    reject_mode: str = "any",
) -> str:
    """判定会签节点是否通过。

    Returns:
        "approved" / "rejected" / "pending"

    Raises:
        ApprovalRuleError: 配置非法（如 count 模式但 min_approvals 缺失/越界）
    """
    if need_all_or not in VALID_MODES:
        raise ApprovalRuleError(f"未知的会签模式：{need_all_or}")

    approvers = unique_approver_ids(approver_ids)
    if not approvers:
        # 无人可审：不能静默通过，也不能假装还在等
        raise ApprovalRuleError("审批人列表为空，无法判定（请检查审批人规则）")

    # 去重后的有效记录：同一审批人只取其最新一次决定
    latest: dict[int, str] = {}
    for rec in records:
        latest[rec.approver_id] = rec.decision

    approve_ids = {aid for aid, d in latest.items() if d == APPROVE and aid in approvers}
    reject_ids = {aid for aid, d in latest.items() if d == REJECT and aid in approvers}

    # 否决优先：默认一人否决即整体否决
    if reject_ids and reject_mode == "any":
        return "rejected"

    approved_count = len(approve_ids)
    rejected_count = len(reject_ids)
    total = len(approvers)
    decided = approved_count + rejected_count

    if need_all_or == MODE_ALL:
        if approved_count == total:
            return "approved"
        if rejected_count > 0 and reject_mode == "all":
            return "rejected"
        return "pending"

    if need_all_or == MODE_ANY:
        if approved_count >= 1:
            return "approved"
        if decided >= total:
            return "rejected"
        return "pending"

    # MODE_COUNT：达到最少通过数即可
    if min_approvals < 1:
        raise ApprovalRuleError("计数会签的 min_approvals 必须 ≥ 1")
    if min_approvals > total:
        raise ApprovalRuleError(
            f"min_approvals({min_approvals}) 超过审批人数({total})，该节点永远无法通过"
        )
    if approved_count >= min_approvals:
        return "approved"
    if decided >= total:
        return "rejected"
    return "pending"


def resolve_escalation_chain(manager_map: dict[int, int | None], start_approver: int) -> list[int]:
    """向上查找审批链，用于审批人离职/不存在时的升级。

    返回从 start 开始的完整上级链（不含 None）。
    若最终无人可用，返回空列表（由调用方决定是否报错）。
    """
    chain: list[int] = []
    current: int | None = start_approver
    seen: set[int] = set()
    while current is not None and current not in seen:
        chain.append(current)
        seen.add(current)
        current = manager_map.get(current)
    return chain


def has_available_approver(chain: list[int], valid_approver_ids: set[int]) -> int | None:
    """在升级链中找到第一个有效的审批人；都无效则返回 None。

    None 意味着**不能静默跳过**——调用方必须显式处理
    （升级到更高层或转人工），见 approval_engine §3.2。
    """
    for aid in chain:
        if aid in valid_approver_ids:
            return aid
    return None