"""W15 审批多条件分支测试（问题②：多条件各走各的分支，画布树状结构）。

数据结构（前端 FlowCanvas 同步）：
    branches: {
      cases: [ {expr, targets}, ... ],   # 顺序求值，第一个真命中
      else: [...]                        # 全不中兜底（可空=结束）
    }
旧二元 branches.true/false 完全向后兼容。
"""
from __future__ import annotations

from app.services.approval_routing import next_node_key
from app.services.approval_template import validate_definition

NODES = [
    {"id": "start", "type": "approval", "name": "主管审批",
     "approver_rule": {"type": "direct_manager"}},
    {"id": "cond", "type": "condition", "name": "金额分级",
     "branches": {
         "cases": [
             {"expr": "amount >= 10000", "targets": ["gm"]},
             {"expr": "amount >= 1000", "targets": ["manager"]},
         ],
         "else": ["supervisor"],
     }},
    {"id": "gm", "type": "approval", "name": "总经理审批",
     "approver_rule": {"type": "specified_user", "user_ids": [1]}},
    {"id": "manager", "type": "approval", "name": "经理审批",
     "approver_rule": {"type": "specified_user", "user_ids": [2]}},
    {"id": "supervisor", "type": "approval", "name": "主管复审",
     "approver_rule": {"type": "specified_user", "user_ids": [3]}},
]


class TestMultiCaseRouting:
    def test_first_case_hit(self):
        key, node = next_node_key(NODES, "start", {"amount": 15000})
        assert key == "gm" and node["name"] == "总经理审批"

    def test_second_case_hit(self):
        key, node = next_node_key(NODES, "start", {"amount": 5000})
        assert key == "manager" and node["name"] == "经理审批"

    def test_else_fallback(self):
        key, node = next_node_key(NODES, "start", {"amount": 100})
        assert key == "supervisor" and node["name"] == "主管复审"

    def test_empty_else_ends_flow(self):
        nodes = [
            {"id": "a", "type": "approval", "name": "A",
             "approver_rule": {"type": "specified_user", "user_ids": [1]}},
            {"id": "c", "type": "condition", "name": "C",
             "branches": {"cases": [{"expr": "days > 3", "targets": ["a"]}], "else": []}},
        ]
        # 从条件节点穿透：days=1 全不中、else 空 → 流程结束
        key, node = next_node_key(nodes, "c", {"days": 1})
        assert key is None and node is None

    def test_condition_first_hit_by_order_not_value(self):
        """多分支按书写顺序互斥：amount=12000 同时满足两条 case，取第一条。"""
        key, _ = next_node_key(NODES, "start", {"amount": 12000})
        assert key == "gm"

    def test_invalid_expr_case_skipped(self):
        """表达式求值异常的 case 跳过（fail-closed 不命中），继续后面 case。"""
        nodes = [
            {"id": "c", "type": "condition", "name": "C",
             "branches": {"cases": [
                 {"expr": "undefined_var > 1", "targets": ["x"]},
                 {"expr": "days > 1", "targets": ["y"]},
             ], "else": []}},
            {"id": "x", "type": "approval", "name": "X",
             "approver_rule": {"type": "specified_user", "user_ids": [1]}},
            {"id": "y", "type": "approval", "name": "Y",
             "approver_rule": {"type": "specified_user", "user_ids": [2]}},
        ]
        key, node = next_node_key(nodes, "c", {"days": 5})
        assert key == "y"


class TestLegacyBinaryCompat:
    def test_true_false_still_works(self):
        nodes = [
            {"id": "c", "type": "condition", "name": "C",
             "condition": {"expr": "days > 3"},
             "branches": {"true": ["long"], "false": ["short"]}},
            {"id": "long", "type": "approval", "name": "L",
             "approver_rule": {"type": "specified_user", "user_ids": [1]}},
            {"id": "short", "type": "approval", "name": "S",
             "approver_rule": {"type": "specified_user", "user_ids": [2]}},
        ]
        assert next_node_key(nodes, "c", {"days": 5})[0] == "long"
        assert next_node_key(nodes, "c", {"days": 1})[0] == "short"

    def test_eval_fail_closed_to_false(self):
        nodes = [
            {"id": "c", "type": "condition", "name": "C",
             "condition": {"expr": "days > 3"},
             "branches": {"true": ["long"], "false": ["short"]}},
            {"id": "long", "type": "approval", "name": "L",
             "approver_rule": {"type": "specified_user", "user_ids": [1]}},
            {"id": "short", "type": "approval", "name": "S",
             "approver_rule": {"type": "specified_user", "user_ids": [2]}},
        ]
        assert next_node_key(nodes, "c", {})[0] == "short"


class TestMultiCaseValidation:
    def test_valid_multi_case(self):
        errors = validate_definition({"nodes": NODES})
        assert errors == []

    def test_case_missing_expr(self):
        bad = [
            {"id": "c", "type": "condition", "name": "C",
             "branches": {"cases": [{"targets": ["a"]}], "else": []}},
            {"id": "a", "type": "approval", "name": "A",
             "approver_rule": {"type": "specified_user", "user_ids": [1]}},
        ]
        errors = validate_definition({"nodes": bad})
        assert any("缺少表达式" in e for e in errors)

    def test_case_bad_expr_syntax(self):
        bad = [
            {"id": "c", "type": "condition", "name": "C",
             "branches": {"cases": [{"expr": "days >>> 3", "targets": ["a"]}], "else": []}},
            {"id": "a", "type": "approval", "name": "A",
             "approver_rule": {"type": "specified_user", "user_ids": [1]}},
        ]
        errors = validate_definition({"nodes": bad})
        assert any("语法错误" in e for e in errors)

    def test_case_dangling_target(self):
        bad = [
            {"id": "c", "type": "condition", "name": "C",
             "branches": {"cases": [{"expr": "days > 1", "targets": ["ghost"]}],
                          "else": []}},
        ]
        errors = validate_definition({"nodes": bad})
        assert any("不存在" in e for e in errors)

    def test_condition_without_expr_and_cases_rejected(self):
        bad = [{"id": "c", "type": "condition", "name": "C"}]
        errors = validate_definition({"nodes": bad})
        assert any("condition.expr" in e for e in errors)


class TestBranchExclusivity:
    """W15 补充：命中 A 分支后不得顺序误入 B 分支（互斥 + 汇聚）。"""

    def test_after_case_target_skips_sibling_targets(self):
        """hours=10 走 n_gm 后，下一步应跳过 n_mgr/n_hr：无汇聚点 = 结束。"""
        nodes = [
            {"id": "lead", "type": "approval", "name": "L",
             "approver_rule": {"type": "specified_user", "user_ids": [1]}},
            {"id": "cond", "type": "condition", "name": "C",
             "condition": {"expr": "hours >= 4"},
             "branches": {
                 "cases": [
                     {"expr": "hours >= 8", "targets": ["gm"]},
                     {"expr": "hours >= 4", "targets": ["mgr"]},
                 ],
                 "else": ["hr"]}},
            {"id": "gm", "type": "approval", "name": "G",
             "approver_rule": {"type": "specified_user", "user_ids": [1]}},
            {"id": "mgr", "type": "approval", "name": "M",
             "approver_rule": {"type": "specified_user", "user_ids": [1]}},
            {"id": "hr", "type": "approval", "name": "H",
             "approver_rule": {"type": "specified_user", "user_ids": [1]}},
        ]
        # 命中 gm（第一个 case）
        assert next_node_key(nodes, "lead", {"hours": 10})[0] == "gm"
        # gm 处理完：mgr/hr 是同条件兄弟目标 → 跳过 → 流程结束
        assert next_node_key(nodes, "gm", {"hours": 10}) == (None, None)
        # mgr 处理完同理
        assert next_node_key(nodes, "mgr", {"hours": 5}) == (None, None)

    def test_branches_converge_to_common_next(self):
        """有汇聚点：分支目标之后还有公共节点 → 命中分支后走到汇聚点。"""
        nodes = [
            {"id": "lead", "type": "approval", "name": "L",
             "approver_rule": {"type": "specified_user", "user_ids": [1]}},
            {"id": "cond", "type": "condition", "name": "C",
             "branches": {
                 "cases": [{"expr": "a > 1", "targets": ["x"]}],
                 "else": ["y"]}},
            {"id": "x", "type": "approval", "name": "X",
             "approver_rule": {"type": "specified_user", "user_ids": [1]}},
            {"id": "y", "type": "approval", "name": "Y",
             "approver_rule": {"type": "specified_user", "user_ids": [1]}},
            {"id": "end_task", "type": "approval", "name": "归档",
             "approver_rule": {"type": "specified_user", "user_ids": [2]}},
        ]
        # x 处理完：y 是兄弟 → 跳过 → 到公共汇聚点 end_task
        assert next_node_key(nodes, "x", {"a": 5})[0] == "end_task"
        assert next_node_key(nodes, "y", {"a": 0})[0] == "end_task"

    def test_legacy_true_false_sibling_exclusion(self):
        """旧二元结构同样互斥：true 目标走完不落到 false 目标。"""
        nodes = [
            {"id": "c", "type": "condition", "name": "C",
             "condition": {"expr": "d > 3"},
             "branches": {"true": ["t1"], "false": ["f1"]}},
            {"id": "t1", "type": "approval", "name": "T",
             "approver_rule": {"type": "specified_user", "user_ids": [1]}},
            {"id": "f1", "type": "approval", "name": "F",
             "approver_rule": {"type": "specified_user", "user_ids": [1]}},
        ]
        assert next_node_key(nodes, "t1", {"d": 5}) == (None, None)
