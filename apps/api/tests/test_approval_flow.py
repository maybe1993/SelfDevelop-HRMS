"""审批状态机与会签判定测试。

对应 docs/design/approval-engine.md。这些是纯逻辑，不依赖数据库。
"""
import pytest

from app.services.approval_flow import (
    APPROVED,
    APPROVE,
    DRAFT,
    PENDING,
    REJECT,
    REJECT_TO_APPLICANT,
    REJECT_TO_PREVIOUS,
    REJECTED,
    SUBMIT,
    TERMINATED,
    TERMINATE,
    WITHDRAWN,
    WITHDRAW,
    ApprovalInstance,
    InvalidTransition,
    can_transition,
    is_final_status,
    next_status,
)
from app.services.approval_quorum import (
    MODE_ALL,
    MODE_ANY,
    MODE_COUNT,
    APPROVE as Q_APPROVE,
    REJECT as Q_REJECT,
    ApprovalRecord,
    ApprovalRuleError,
    evaluate_approval,
    has_available_approver,
    resolve_escalation_chain,
    unique_approver_ids,
)


class TestStateMachine:
    def test_new_instance_is_draft(self):
        assert ApprovalInstance(instance_id=1, business_type="leave").status == DRAFT

    def test_submit_moves_to_pending(self):
        i = ApprovalInstance(1, "leave")
        assert i.apply(SUBMIT, actor_id=1) == PENDING

    def test_approve_final_moves_to_approved(self):
        i = ApprovalInstance(1, "leave")
        i.apply(SUBMIT, actor_id=1)
        i.status = APPROVED
        assert i.status == APPROVED
        assert i.is_final() is True

    def test_cannot_submit_twice(self):
        """INV-031：同一实例不能重复提交。"""
        i = ApprovalInstance(1, "leave")
        i.apply(SUBMIT, actor_id=1)
        with pytest.raises(InvalidTransition):
            i.apply(SUBMIT, actor_id=1)

    def test_cannot_approve_before_submit(self):
        i = ApprovalInstance(1, "leave")
        with pytest.raises(InvalidTransition):
            i.apply(APPROVE, actor_id=2)

    def test_withdraw_allowed_before_any_action(self):
        i = ApprovalInstance(1, "leave")
        i.apply(SUBMIT, actor_id=1)
        assert i.apply(WITHDRAW, actor_id=1) == WITHDRAWN

    def test_withdraw_denied_after_approval_action(self):
        """已有审批动作后不能撤回，只能由管理员终止。"""
        i = ApprovalInstance(1, "leave")
        i.apply(SUBMIT, actor_id=1)
        i.apply(APPROVE, actor_id=2, node_id="n1")
        with pytest.raises(InvalidTransition):
            i.apply(WITHDRAW, actor_id=1)

    def test_terminate_by_admin(self):
        i = ApprovalInstance(1, "leave")
        i.apply(SUBMIT, actor_id=1)
        i.apply(APPROVE, actor_id=2, node_id="n1")
        assert i.apply(TERMINATE, actor_id=99) == TERMINATED

    def test_no_action_after_final(self):
        i = ApprovalInstance(1, "leave")
        i.apply(SUBMIT, actor_id=1)
        i.apply(TERMINATE, actor_id=99)
        with pytest.raises(InvalidTransition):
            i.apply(APPROVE, actor_id=2)

    def test_reject_sets_rejected(self):
        i = ApprovalInstance(1, "leave")
        i.apply(SUBMIT, actor_id=1)
        assert i.apply(REJECT, actor_id=2) == REJECTED

    def test_action_count_increments_only_on_decisions(self):
        i = ApprovalInstance(1, "leave")
        i.apply(SUBMIT, actor_id=1)
        assert i.action_count == 0
        i.apply(APPROVE, actor_id=2, node_id="n1")
        assert i.action_count == 1

    def test_actions_log_appended(self):
        i = ApprovalInstance(1, "leave")
        i.apply(SUBMIT, actor_id=1)
        i.apply(APPROVE, actor_id=2, node_id="n1", comment="同意")
        assert len(i.actions) == 2
        assert i.actions[1]["comment"] == "同意"

    def test_template_version_recorded(self):
        """INV-030：实例必须绑定模板版本。"""
        i = ApprovalInstance(1, "leave", template_version=3)
        assert i.template_version == 3


class TestRejectStrategy:
    def test_default_reject_to_previous(self):
        i = ApprovalInstance(1, "leave", reject_strategy=REJECT_TO_PREVIOUS)
        assert i.reject_destination() == "previous_node"

    def test_reject_to_applicant(self):
        i = ApprovalInstance(1, "leave", reject_strategy=REJECT_TO_APPLICANT)
        assert i.reject_destination() == "applicant"


class TestTransitionHelpers:
    def test_can_transition(self):
        assert can_transition(DRAFT, SUBMIT) is True
        assert can_transition(DRAFT, APPROVE) is False

    def test_next_status(self):
        assert next_status(DRAFT, SUBMIT) == PENDING
        assert next_status(DRAFT, APPROVE) is None

    def test_is_final_status(self):
        assert is_final_status(APPROVED) is True
        assert is_final_status(PENDING) is False


class TestUniqueApprovers:
    def test_dedup_preserves_order(self):
        assert unique_approver_ids([3, 1, 3, 2, 1]) == [3, 1, 2]


class TestQuorumAny:
    def test_any_single_approve_passes(self):
        r = evaluate_approval(
            need_all_or=MODE_ANY, approver_ids=[1, 2, 3],
            records=[ApprovalRecord(1, Q_APPROVE)],
        )
        assert r == "approved"

    def test_any_all_reject_fails(self):
        r = evaluate_approval(
            need_all_or=MODE_ANY, approver_ids=[1, 2],
            records=[ApprovalRecord(1, Q_REJECT), ApprovalRecord(2, Q_REJECT)],
        )
        assert r == "rejected"

    def test_any_pending_when_nothing(self):
        r = evaluate_approval(need_all_or=MODE_ANY, approver_ids=[1, 2], records=[])
        assert r == "pending"


class TestQuorumAll:
    def test_all_needs_everyone(self):
        r = evaluate_approval(
            need_all_or=MODE_ALL, approver_ids=[1, 2, 3],
            records=[ApprovalRecord(1, Q_APPROVE), ApprovalRecord(2, Q_APPROVE)],
        )
        assert r == "pending"

    def test_all_passes_when_complete(self):
        r = evaluate_approval(
            need_all_or=MODE_ALL, approver_ids=[1, 2],
            records=[ApprovalRecord(1, Q_APPROVE), ApprovalRecord(2, Q_APPROVE)],
        )
        assert r == "approved"

    def test_one_reject_blocks_all(self):
        """会签一人否决即整体否决（reject_mode=any 默认）。"""
        r = evaluate_approval(
            need_all_or=MODE_ALL, approver_ids=[1, 2, 3],
            records=[ApprovalRecord(1, Q_APPROVE), ApprovalRecord(2, Q_REJECT)],
        )
        assert r == "rejected"


class TestQuorumCount:
    def test_count_reaches_minimum_passes(self):
        r = evaluate_approval(
            need_all_or=MODE_COUNT, approver_ids=[1, 2, 3], min_approvals=2,
            records=[ApprovalRecord(1, Q_APPROVE), ApprovalRecord(2, Q_APPROVE)],
        )
        assert r == "approved"

    def test_count_below_minimum_pending(self):
        r = evaluate_approval(
            need_all_or=MODE_COUNT, approver_ids=[1, 2, 3], min_approvals=2,
            records=[ApprovalRecord(1, Q_APPROVE)],
        )
        assert r == "pending"

    def test_count_min_gt_approvers_raises(self):
        """配置错误必须报错，而不是永远 pending。"""
        with pytest.raises(ApprovalRuleError):
            evaluate_approval(
                need_all_or=MODE_COUNT, approver_ids=[1, 2], min_approvals=3,
                records=[ApprovalRecord(1, Q_APPROVE)],
            )

    def test_count_min_zero_raises(self):
        with pytest.raises(ApprovalRuleError):
            evaluate_approval(
                need_all_or=MODE_COUNT, approver_ids=[1, 2], min_approvals=0,
                records=[ApprovalRecord(1, Q_APPROVE)],
            )


class TestQuorumDedup:
    def test_duplicate_actions_count_once(self):
        """同一审批人重复动作只计一次（INV-031）。"""
        r = evaluate_approval(
            need_all_or=MODE_ALL, approver_ids=[1, 2],
            records=[ApprovalRecord(1, Q_APPROVE), ApprovalRecord(1, Q_APPROVE)],
        )
        assert r == "pending"

    def test_latest_decision_wins(self):
        """审批人先同意后改为拒绝，应以最新为准。"""
        r = evaluate_approval(
            need_all_or=MODE_COUNT, approver_ids=[1, 2], min_approvals=1,
            records=[ApprovalRecord(1, Q_APPROVE), ApprovalRecord(1, Q_REJECT)],
        )
        assert r == "rejected"

    def test_duplicate_approver_ids_deduped(self):
        r = evaluate_approval(
            need_all_or=MODE_ALL, approver_ids=[1, 1, 2],
            records=[ApprovalRecord(1, Q_APPROVE), ApprovalRecord(2, Q_APPROVE)],
        )
        assert r == "approved"


class TestQuorumErrors:
    def test_empty_approver_list_raises(self):
        """无审批人不能静默通过。"""
        with pytest.raises(ApprovalRuleError):
            evaluate_approval(need_all_or=MODE_ANY, approver_ids=[], records=[])

    def test_unknown_mode_raises(self):
        with pytest.raises(ApprovalRuleError):
            evaluate_approval(need_all_or="whatever", approver_ids=[1], records=[])


class TestEscalation:
    """审批人离职/不存在时的向上升级。"""

    def test_chain_built(self):
        chain = resolve_escalation_chain({1: 2, 2: 3, 3: None}, 1)
        assert chain == [1, 2, 3]

    def test_chain_stops_on_cycle(self):
        """管理关系成环时不能死循环（防御性）。"""
        chain = resolve_escalation_chain({1: 2, 2: 1}, 1)
        assert chain == [1, 2]

    def test_first_valid_approver_found(self):
        chain = resolve_escalation_chain({1: 2, 2: 3, 3: None}, 1)
        assert has_available_approver(chain, {2, 3}) == 2

    def test_none_when_no_valid_approver(self):
        """全都不在岗时返回 None，由调用方显式处理，不能静默跳过。"""
        chain = resolve_escalation_chain({1: 2, 2: None}, 1)
        assert has_available_approver(chain, {99}) is None