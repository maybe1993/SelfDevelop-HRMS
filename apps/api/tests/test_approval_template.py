"""审批模板校验测试。

重点：配置错误的模板必须在发布前被拦住，
否则会导致申请卡死、待办丢失（见 approval_template.py 说明）。
"""
import pytest

from app.services.approval_template import (
    TemplateValidationError,
    build_dedup_key,
    validate_business_type,
    validate_definition,
)


def mgr_node(key="n1", name="主管审批"):
    return {
        "id": key,
        "type": "approval",
        "name": name,
        "approver_rule": {"type": "direct_manager"},
    }


def end_node(key="n_end"):
    return {"id": key, "type": "end", "name": "结束"}


VALID = {"nodes": [mgr_node(), end_node()]}


class TestValidTemplates:
    def test_simple_template_valid(self):
        assert validate_definition(VALID) == []

    def test_cc_or_template_valid(self):
        d = {
            "nodes": [
                {
                    "id": "n1", "type": "cc_or", "name": "会签",
                    "approver_rule": {"type": "role", "role": "hr"},
                    "need_all_or": "count", "min_approvals": 2,
                },
                end_node(),
            ]
        }
        assert validate_definition(d) == []

    def test_condition_template_valid(self):
        d = {
            "nodes": [
                mgr_node(),
                {
                    "id": "n2", "type": "condition", "name": "是否超 3 天",
                    "condition": {"expr": "leave_days > 3"},
                    "branches": {"true": ["n3"], "false": ["n_end"]},
                },
                {
                    "id": "n3", "type": "approval", "name": "高管审批",
                    "approver_rule": {"type": "specified_user", "user_ids": [1]},
                },
                end_node(),
            ]
        }
        assert validate_definition(d) == []

    def test_all_ten_business_types_accepted(self):
        from app.models.approval import BUSINESS_TYPES

        for bt in BUSINESS_TYPES:
            validate_business_type(bt)


class TestStructuralErrors:
    def test_missing_nodes(self):
        assert validate_definition({}) != []

    def test_empty_nodes(self):
        assert validate_definition({"nodes": []}) != []

    def test_definition_not_object(self):
        assert validate_definition("not a dict") != []

    def test_duplicate_node_id_rejected(self):
        d = {"nodes": [mgr_node("n1"), mgr_node("n1"), end_node()]}
        errs = validate_definition(d)
        assert any("重复" in e for e in errs)

    def test_missing_end_node(self):
        """W12：结束节点隐含，模板不再强制显式 end 节点——合法且无错误。"""
        d = {"nodes": [mgr_node()]}
        errs = validate_definition(d)
        assert not any("结束节点" in e for e in errs)

    def test_first_node_cannot_be_end(self):
        d = {"nodes": [end_node(), mgr_node()]}
        errs = validate_definition(d)
        assert any("第一个节点" in e for e in errs)

    def test_missing_node_name(self):
        d = {"nodes": [{"id": "n1", "type": "approval", "approver_rule": {"type": "role", "role": "x"}}, end_node()]}
        assert any("名称" in e for e in validate_definition(d))


class TestApproverRuleErrors:
    def test_approval_without_rule(self):
        d = {"nodes": [{"id": "n1", "type": "approval", "name": "审批"}, end_node()]}
        errs = validate_definition(d)
        assert any("approver_rule" in e for e in errs)

    def test_invalid_rule_type(self):
        d = {
            "nodes": [
                {"id": "n1", "type": "approval", "name": "审批",
                 "approver_rule": {"type": "magic"}},
                end_node(),
            ]
        }
        errs = validate_definition(d)
        assert any("审批人规则类型" in e for e in errs)

    def test_specified_user_without_ids(self):
        d = {
            "nodes": [
                {"id": "n1", "type": "approval", "name": "审批",
                 "approver_rule": {"type": "specified_user"}},
                end_node(),
            ]
        }
        errs = validate_definition(d)
        assert any("user_ids" in e for e in errs)

    def test_role_without_role(self):
        d = {
            "nodes": [
                {"id": "n1", "type": "approval", "name": "审批",
                 "approver_rule": {"type": "role"}},
                end_node(),
            ]
        }
        errs = validate_definition(d)
        assert any("role" in e for e in errs)


class TestQuorumErrors:
    def test_invalid_need_all_or(self):
        d = {
            "nodes": [
                {"id": "n1", "type": "cc_or", "name": "会签",
                 "approver_rule": {"type": "role", "role": "hr"},
                 "need_all_or": "whatever"},
                end_node(),
            ]
        }
        errs = validate_definition(d)
        assert any("会签模式" in e for e in errs)

    def test_count_without_min_approvals(self):
        d = {
            "nodes": [
                {"id": "n1", "type": "cc_or", "name": "会签",
                 "approver_rule": {"type": "role", "role": "hr"},
                 "need_all_or": "count"},
                end_node(),
            ]
        }
        errs = validate_definition(d)
        assert any("min_approvals" in e for e in errs)

    def test_count_with_zero_min_approvals(self):
        d = {
            "nodes": [
                {"id": "n1", "type": "cc_or", "name": "会签",
                 "approver_rule": {"type": "role", "role": "hr"},
                 "need_all_or": "count", "min_approvals": 0},
                end_node(),
            ]
        }
        assert any("min_approvals" in e for e in validate_definition(d))


class TestConditionErrors:
    def test_condition_without_expr(self):
        d = {
            "nodes": [
                {"id": "n1", "type": "condition", "name": "条件",
                 "branches": {"true": ["n_end"]}},
                end_node(),
            ]
        }
        assert any("condition.expr" in e for e in validate_definition(d))

    def test_condition_syntax_error(self):
        d = {
            "nodes": [
                {"id": "n1", "type": "condition", "name": "条件",
                 "condition": {"expr": "1 +"}, "branches": {"true": ["n_end"]}},
                end_node(),
            ]
        }
        errs = validate_definition(d)
        assert any("语法错误" in e for e in errs)

    def test_condition_branch_points_to_missing_node(self):
        d = {
            "nodes": [
                {"id": "n1", "type": "condition", "name": "条件",
                 "condition": {"expr": "1 > 0"}, "branches": {"true": ["ghost"]}},
                end_node(),
            ]
        }
        errs = validate_definition(d)
        assert any("不存在的节点" in e for e in errs)

    def test_condition_without_branches(self):
        """W12：branches 可空（空 = 该分支直接结束），不再视为配置错误。"""
        d = {
            "nodes": [
                {"id": "n1", "type": "condition", "name": "条件",
                 "condition": {"expr": "1 > 0"}},
                end_node(),
            ]
        }
        errs = validate_definition(d)
        assert not any("branches" in e for e in errs)


class TestErrorAggregation:
    def test_collects_multiple_errors(self):
        """HR 配错时应一次看到全部问题，而不是改一个报一个。"""
        d = {
            "nodes": [
                {"id": "n1", "type": "approval"},
                {"id": "n1", "type": "approval"},
                {"id": "n3", "type": "unknown_type"},
            ]
        }
        errs = validate_definition(d)
        assert len(errs) >= 3


class TestBusinessType:
    def test_invalid_business_type_raises(self):
        with pytest.raises(TemplateValidationError):
            validate_business_type("not_a_type")


class TestDedupKey:
    def test_key_format(self):
        assert build_dedup_key(1, "n1", 5) == "1:n1:5"

    def test_same_node_same_assignee_same_key(self):
        """INV-031：同一实例同一节点同一审批人只产生一条待办。"""
        assert build_dedup_key(1, "n1", 5) == build_dedup_key(1, "n1", 5)

    def test_different_assignee_different_key(self):
        assert build_dedup_key(1, "n1", 5) != build_dedup_key(1, "n1", 6)

    def test_different_node_different_key(self):
        assert build_dedup_key(1, "n1", 5) != build_dedup_key(1, "n2", 5)