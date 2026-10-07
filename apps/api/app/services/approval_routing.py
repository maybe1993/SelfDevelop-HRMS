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
    - 当前节点是条件节点：
      * W15 多条件分支（branches.cases 非空）：按顺序对每个 case.expr 求值，
        第一个为真的 case 生效，取其 targets 里第一个存在的目标节点；
        全部为假走 else（branches.true/false 或空=结束）。
      * 旧二元分支：对 condition.expr 求值（fail-closed = false 分支），
        取 branches.true/false 里第一个存在的目标节点。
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
        side, targets = _resolve_condition_targets(cur, nodes, variables)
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
    # W15：若当前节点是某条件节点 cases/else 的分支目标，则跳过**同条件节点下的其他分支目标**，
    # 直接落 to 条件节点之后的第一个"非分支目标"节点（汇聚点）；没有汇聚点 = 流程结束。
    # —— 否则命中 A 分支处理完后会顺序误入 B 分支的节点（多分支互斥语义被破坏）。
    sibling_targets = _sibling_branch_targets(nodes, current_key)
    i = idx + 1
    while i < len(nodes):
        node = nodes[i]
        if not isinstance(node, dict):
            i += 1
            continue
        ntype = node.get("type")
        if ntype == NODE_END:
            return None, None
        nkey = node.get("id") or node.get("key")
        if sibling_targets and nkey in sibling_targets:
            # 同一条件的其他分支目标：跳过（互斥）
            i += 1
            continue
        if ntype == NODE_CONDITION:
            if not isinstance(node.get("branches"), dict):
                # 从未配置过 branches 的旧数据：保持顺序穿透（向后兼容）
                i += 1
                continue
            side, targets = _resolve_condition_targets(node, nodes, variables)
            for t in targets:
                tnode = find_node(nodes, t)
                if tnode is None:
                    continue
                if tnode.get("type") == NODE_END:
                    return None, None
                return tnode.get("id") or tnode.get("key"), tnode
            # branches 已配置但该侧为空（或指向的节点都不存在）→ 该分支直接结束
            return None, None
        return nkey, node
    return None, None


def _sibling_branch_targets(nodes: list[dict], node_key: str) -> set[str]:
    """返回与 node_key 同属一个条件节点的**其他**分支目标 key 集合。

    - 旧二元结构：true/false 互为兄弟
    - W15 cases 结构：同条件节点下所有 cases[].targets 与 else 中，除 node_key 外的全体
    - node_key 不是任何分支目标时返回空集（不影响顺序推进）
    """
    siblings: set[str] = set()
    hit = False
    for n in nodes:
        if not isinstance(n, dict) or n.get("type") != NODE_CONDITION:
            continue
        branches = n.get("branches") or {}
        if not isinstance(branches, dict):
            continue
        all_targets: set[str] = set()
        for side in ("true", "false"):
            ts = branches.get(side) or []
            if isinstance(ts, list):
                all_targets.update(t for t in ts if isinstance(t, str))
        cases = branches.get("cases")
        if isinstance(cases, list):
            for case in cases:
                if isinstance(case, dict):
                    ts = case.get("targets") or []
                    if isinstance(ts, list):
                        all_targets.update(t for t in ts if isinstance(t, str))
        ts = branches.get("else") or []
        if isinstance(ts, list):
            all_targets.update(t for t in ts if isinstance(t, str))
        if node_key in all_targets:
            hit = True
            siblings |= all_targets
    if hit:
        siblings.discard(node_key)
    return siblings


def _resolve_condition_targets(
    node: dict, nodes: list[dict], variables: dict
) -> tuple[str, list[str]]:
    """解析条件节点的目标列表，返回 (命中的分支标签, 目标节点 key 列表)。

    W15 多条件分支结构：
        branches: {
          cases: [ {expr: "days > 3", targets: ["k1","k2"]},
                   {expr: "days > 1", targets: ["k3"]} ],
          else: ["k4"]            # 兜底（可空=结束）
        }
    - cases 按顺序求值，第一个真命中（≠ 旧 true/false 单一布尔语义：
      多个条件可各走各的分支，互斥按书写顺序）
    - 全部为假 → else
    求值失败（表达式异常）的 case 跳过（fail-closed：不命中）。

    旧二元结构（cases 缺失）：condition.expr 求值 true/false，
    fail-closed 到 false。
    """
    branches = node.get("branches") or {}
    cases = branches.get("cases")
    if isinstance(cases, list) and cases:
        for case in cases:
            if not isinstance(case, dict):
                continue
            expr = case.get("expr")
            if not expr:
                continue
            try:
                if evaluate_condition(expr, variables):
                    return "case", list(case.get("targets") or [])
            except Exception:
                continue
        return "else", list(branches.get("else") or [])
    # 旧二元
    side = _eval_condition(node, variables)
    return side, list(branches.get(side) or [])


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
