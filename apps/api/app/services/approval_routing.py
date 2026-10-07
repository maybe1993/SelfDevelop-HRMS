"""审批流节点路由引擎（W12 用户反馈⑥⑧：条件分支执行逻辑）。

此前引擎只支持线性流程（nodes[idx+1]），条件分支节点存了 branches
但没人消费——(1 and 2) or (3 and 4) 的组合条件也无法表达。

本模块职责（纯逻辑，可单测）：
1. resolve_condition_expr  —— 把条件构建器的分组行转成表达式字符串
2. next_node_key           —— 给定模板定义与当前节点，返回下一个要执行的节点
   （条件节点按表达式求值走 true/false 分支；普通节点按定义顺序）
3. find_first_approval     —— 从指定节点起找第一个可执行的审批/抄送节点

表达式语法与 services/expr.py 对齐（白名单 AST，禁 eval），
支持括号分组 → (1 and 2) or (3 and 4) 天然可用。
"""
from __future__ import annotations

from app.models.approval import (
    NODE_APPROVAL,
    NODE_CC_OR,
    NODE_CONDITION,
    NODE_END,
)
from app.services.expr import evaluate_condition

APPROVABLE_TYPES = frozenset({NODE_APPROVAL, NODE_CC_OR, "approve"})  # approve=旧格式


def resolve_condition_expr(groups: list[list[dict]], joins: list[str]) -> str:
    """把条件构建器的分组结构转成表达式。

    groups: 分组列表，每组是若干行 [{field, op, value}]（组内 and）
    joins:  组间连接词列表，len = len(groups)-1，元素 'and' | 'or'

    例：groups=[[{days,>,3},{amount,>=,100}], [{urgent,==,1}]], joins=['or']
      → "(days > 3 and amount >= 100) or (urgent == 1)"
    """
    parts: list[str] = []
    for g in groups:
        conds = [f"{r['field']} {r['op']} {r['value']}" for r in g if r.get("field")]
        if len(conds) > 1:
            parts.append("(" + " and ".join(conds) + ")")
        elif conds:
            parts.append(conds[0])
    if not parts:
        return "true"
    out = parts[0]
    for i, j in enumerate(joins[: len(parts) - 1]):
        out += f" {j} {parts[i + 1]}"
    return out


def find_node(nodes: list[dict], key: str) -> dict | None:
    for n in nodes:
        if isinstance(n, dict) and (n.get("id") or n.get("key")) == key:
            return n
    return None


def next_node_key(
    nodes: list[dict],
    current_key: str,
    variables: dict,
) -> tuple[str | None, dict | None]:
    """计算当前节点之后的下一个节点。

    返回 (node_key, node_def)。流程走完返回 (None, None)。

    规则：
    - 当前节点是条件节点：对 condition.expr 求值（fail-closed = false 分支），
      取 branches.true/false 里**第一个存在的**目标节点（用户反馈⑧：
      满足与不满足都要有去向，而不是不满足直接结束）。
    - 普通节点：按定义顺序取下一个；若下一节点是条件节点则**穿透**——
      条件节点本身不产生待办，直接解析到分支目标。
    - 目标是 end 节点 → 返回 (None, None)。
    """
    idx = next(
        (i for i, n in enumerate(nodes)
         if isinstance(n, dict) and (n.get("id") or n.get("key")) == current_key),
        None,
    )
    if idx is None:
        return None, None

    cur = nodes[idx]
    cur_type = cur.get("type")

    if cur_type == NODE_CONDITION:
        side = _eval_condition(cur, variables)
        targets = (cur.get("branches") or {}).get(side) or []
        for t in targets:
            node = find_node(nodes, t)
            if node is None:
                continue
            if node.get("type") == NODE_END:
                return None, None
            return node.get("id") or node.get("key"), node
        # 分支没有可用目标：不满足→结束（fail-closed 但不卡死）
        return None, None

    # 普通节点：顺序下一个；条件节点按规则解析；end 节点 = 流程终点
    i = idx + 1
    while i < len(nodes):
        node = nodes[i]
        if not isinstance(node, dict):
            i += 1
            continue
        ntype = node.get("type")
        if ntype == NODE_END:
            return None, None
        if ntype == NODE_CONDITION:
            if not isinstance(node.get("branches"), dict):
                # 从未配置过 branches 的旧数据：保持顺序穿透（向后兼容）
                i += 1
                continue
            side = _eval_condition(node, variables)
            targets = node["branches"].get(side) or []
            for t in targets:
                tnode = find_node(nodes, t)
                if tnode is None:
                    continue
                if tnode.get("type") == NODE_END:
                    return None, None
                return tnode.get("id") or tnode.get("key"), tnode
            # branches 已配置但该侧为空（或指向的节点都不存在）→ 该分支直接结束
            return None, None
        return node.get("id") or node.get("key"), node
    return None, None


def _eval_condition(node: dict, variables: dict) -> str:
    """条件求值，失败 fail-closed 到 false 分支。"""
    cond = node.get("condition") or {}
    expr = cond.get("expr") if isinstance(cond, dict) else None
    if not expr:
        return "false"
    try:
        return "true" if evaluate_condition(expr, variables) else "false"
    except Exception:
        return "false"


def find_first_approval(nodes: list[dict]) -> dict | None:
    """模板第一个可产生待办的节点（发起申请时用）。条件节点穿透。"""
    for node in nodes:
        if not isinstance(node, dict):
            continue
        ntype = node.get("type")
        if ntype in APPROVABLE_TYPES:
            return node
        if ntype == NODE_CONDITION:
            # 发起时变量只有表单快照，先按 true 分支找起点（HR 配置时
            # 通常把主要路径放 true）；找不到再试 false
            for side in ("true", "false"):
                targets = (node.get("branches") or {}).get(side) or []
                for t in targets:
                    tnode = find_node(nodes, t)
                    if tnode is None:
                        continue
                    if tnode.get("type") in APPROVABLE_TYPES:
                        return tnode
                    if tnode.get("type") == NODE_CONDITION:
                        sub = find_first_approval([tnode, *nodes])
                        if sub is not None:
                            return sub
            continue
        if ntype == NODE_END:
            continue
    return None
