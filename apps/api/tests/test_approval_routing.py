"""W12 审批流路由引擎单测：条件分支 + 组合条件 + 分支穿透。"""
from __future__ import annotations

import pytest

from app.services.approval_routing import (
    find_first_approval,
    next_node_key,
    resolve_condition_expr,
)


def _n(id: str, type: str = "approval", **kw) -> dict:
    return {"id": id, "type": type, "name": id, **kw}


# ---------------- resolve_condition_expr ----------------

def test_expr_single_group_single_row():
    assert resolve_condition_expr(
        [[{"field": "days", "op": ">", "value": "3"}]], []
    ) == "days > 3"


def test_expr_group_and_or_groups():
    """(1 and 2) or (3 and 4) —— 用户反馈⑥的核心场景。"""
    expr = resolve_condition_expr(
        [
            [{"field": "days", "op": ">", "value": "3"}, {"field": "amount", "op": ">=", "value": "100"}],
            [{"field": "urgent", "op": "==", "value": "1"}, {"field": "level", "op": "==", "value": "2"}],
        ],
        ["or"],
    )
    assert expr == "(days > 3 and amount >= 100) or (urgent == 1 and level == 2)"


def test_expr_three_groups():
    expr = resolve_condition_expr(
        [[{"field": "a", "op": ">", "value": "1"}],
         [{"field": "b", "op": ">", "value": "2"}],
         [{"field": "c", "op": ">", "value": "3"}]],
        ["and", "or"],
    )
    assert expr == "a > 1 and b > 2 or c > 3"


# ---------------- next_node_key: 线性 ----------------

def test_linear_flow():
    nodes = [_n("a"), _n("b"), _n("c")]
    assert next_node_key(nodes, "a", {})[0] == "b"
    assert next_node_key(nodes, "c", {})[0] is None


def test_end_node_terminates():
    nodes = [_n("a"), _n("end1", "end")]
    assert next_node_key(nodes, "a", {})[0] is None


# ---------------- next_node_key: 条件分支 ----------------

def test_condition_true_branch():
    """满足条件 → true 分支目标。"""
    nodes = [
        _n("start"),
        _n("cond", "condition", condition={"expr": "days > 3"},
           branches={"true": ["manager2"], "false": ["end"]}),
        _n("manager2"),
        _n("end", "end"),
    ]
    key, node = next_node_key(nodes, "start", {"days": 5})
    # W12：条件节点穿透解析——start 的下一个直接解析到满足分支的目标
    assert key == "manager2"
    key2, node2 = next_node_key(nodes, "cond", {"days": 5})
    assert key2 == "manager2"
    # 不满足 → 走 false 指向 end → 结束
    key3, node3 = next_node_key(nodes, "cond", {"days": 1})
    assert key3 is None and node3 is None


def test_condition_both_branches_to_approvals():
    """用户反馈⑧：满足与不满足都有对应节点。"""
    nodes = [
        _n("cond", "condition", condition={"expr": "amount >= 1000"},
           branches={"true": ["dir", "fin"], "false": ["mgr"]}),
        _n("dir"), _n("fin"), _n("mgr"),
    ]
    assert next_node_key(nodes, "cond", {"amount": 2000})[0] == "dir"
    assert next_node_key(nodes, "cond", {"amount": 100})[0] == "mgr"


def test_condition_group_expression_fail_closed():
    """(days > 3 and amount >= 100) or (urgent == 1) 求值。"""
    nodes = [
        _n("cond", "condition",
           condition={"expr": "(days > 3 and amount >= 100) or (urgent == 1)"},
           branches={"true": ["a"], "false": ["b"]}),
        _n("a"), _n("b"),
    ]
    assert next_node_key(nodes, "cond", {"days": 5, "amount": 200, "urgent": 0})[0] == "a"
    assert next_node_key(nodes, "cond", {"days": 1, "amount": 200, "urgent": 0})[0] == "b"
    assert next_node_key(nodes, "cond", {"days": 1, "amount": 50, "urgent": 1})[0] == "a"


def test_condition_missing_branch_ends():
    """分支为空 → 直接结束（不卡死）。"""
    nodes = [
        _n("cond", "condition", condition={"expr": "days > 3"}, branches={"true": []}),
        _n("a"),
    ]
    assert next_node_key(nodes, "cond", {"days": 9})[0] is None
    # false 分支没配 → 默认结束
    assert next_node_key(nodes, "cond", {"days": 1})[0] is None


def test_condition_after_approval_is_transparent():
    """普通审批的下一个是条件节点 → 穿透到分支目标。"""
    nodes = [
        _n("mgr"),
        _n("cond", "condition", condition={"expr": "days > 3"},
           branches={"true": ["gmr"], "false": []}),
        _n("gmr"),
    ]
    # mgr 通过，days=5 → 穿透到 gmr
    assert next_node_key(nodes, "mgr", {"days": 5})[0] == "gmr"
    # mgr 通过，days=1 → false 分支为空 → 结束
    assert next_node_key(nodes, "mgr", {"days": 1})[0] is None


def test_condition_fail_closed_on_bad_var():
    """变量缺失/表达式错误 → fail-closed 走 false 分支。"""
    nodes = [
        _n("cond", "condition", condition={"expr": "missing_var > 3"},
           branches={"true": ["a"], "false": ["b"]}),
        _n("a"), _n("b"),
    ]
    assert next_node_key(nodes, "cond", {})[0] == "b"


# ---------------- find_first_approval ----------------

def test_first_approval_skips_condition():
    nodes = [
        _n("cond", "condition", condition={"expr": "days > 3"},
           branches={"true": ["b"], "false": ["c"]}),
        _n("b"), _n("c"),
    ]
    assert find_first_approval(nodes)["id"] == "b"


def test_first_approval_linear():
    nodes = [_n("a"), _n("b")]
    assert find_first_approval(nodes)["id"] == "a"
