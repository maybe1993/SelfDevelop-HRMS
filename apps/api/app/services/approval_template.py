"""审批模板校验（纯逻辑）。

对应 docs/design/approval-engine.md §3。

配置错误的模板一旦发布，会导致申请卡死、待办丢失、审批人收不到，
因此发布前必须静态校验，**任一项不通过即拒绝发布**。
"""
from __future__ import annotations

from app.models.approval import (
    BUSINESS_TYPES,
    NODE_APPROVAL,
    NODE_CC_OR,
    NODE_CONDITION,
    NODE_END,
    NODE_FILL,
    NODE_NOTIFY,
    NODE_TRANSFER,
)
from app.services.expr import ExpressionError, parse as parse_expr

BUSINESS_TYPE_LABELS: dict[str, str] = {
    "leave": "请假", "overtime": "加班", "makeup": "补卡",
    "business_trip": "出差", "outing": "外出", "compensatory": "调休",
    "regular": "转正", "transfer": "调动", "resign": "离职",
    "contract": "合同", "salary_adjust": "薪资调整",
    "si_change": "社保变更", "training": "培训报名",
}


VALID_NODE_TYPES = frozenset(
    {NODE_APPROVAL, NODE_CONDITION, NODE_CC_OR, NODE_NOTIFY, NODE_TRANSFER,
     NODE_END, NODE_FILL}
)

VALID_EMPTY_ACTIONS = frozenset({"terminate", "auto_skip"})

VALID_APPROVER_RULE_TYPES = frozenset(
    {"direct_manager", "department_manager", "role", "specified_user", "position", "expression"}
)


class TemplateValidationError(Exception):
    """模板非法。message 用可直接展示给 HR 的中文说明。"""


def _normalize_node(node: dict, idx: int) -> dict:
    """兼容旧格式节点定义（W9 种子数据）：
    - 无 id 但有 key → 用 key 当 id
    - type=approve（旧值）→ approval
    - 旧式 assignee_id → approver_rule.specified_user
    """
    out = dict(node)
    had_name = bool(out.get("name"))
    if not out.get("id"):
        out["id"] = out.get("key") or f"node-{idx + 1}"
    if out.get("type") == "approve":
        out["type"] = NODE_APPROVAL
    if "assignee_id" in out and "approver_rule" not in out:
        out["approver_rule"] = {"type": "specified_user", "user_ids": [out["assignee_id"]]}
    if not out.get("name"):
        out["name"] = out["id"]
    # 标记原名缺失，供校验器报告（缺名称是 HR 配置错误，不能静默放过）
    if not had_name:
        out["_name_missing"] = True
    return out


def validate_definition(definition: object) -> list[str]:
    """校验模板定义，返回错误列表（空列表 = 合法）。

    收集**全部**错误而不是遇到第一个就抛错——
    HR 配错时一次性看到所有问题，比改一次报一个更友好。
    """
    errors: list[str] = []

    if not isinstance(definition, dict):
        return ["模板定义必须是对象"]

    nodes = definition.get("nodes")
    if not nodes or not isinstance(nodes, list):
        return ["模板必须包含 nodes 节点列表"]

    # 归一化旧格式（校验在副本上进行，不改调用方数据）
    normalized = [
        _normalize_node(n, i) if isinstance(n, dict) else n
        for i, n in enumerate(nodes)
    ]
    nodes = normalized

    node_keys: set[str] = set()
    real_keys: set[str] = set()  # 纯节点 id/key（存在性判断基准）
    ref_keys: set[str] = set()  # 分支目标引用（W15：cases/else 收集）
    for idx, node in enumerate(nodes):
        label = f"第 {idx + 1} 个节点"
        if not isinstance(node, dict):
            errors.append(f"{label}：节点定义必须是对象")
            continue

        key = node.get("id")
        if not key or not isinstance(key, str):
            errors.append(f"{label}：缺少节点 id")
            key = node.get("key")  # W12：旧格式无 id 时回退 key（引用完整性按 key 校验）
        else:
            if key in node_keys:
                errors.append(f"{label}：节点 id「{key}」重复")
            node_keys.add(key)
            real_keys.add(key)
        if node.get("key"):
            node_keys.add(node["key"])
            real_keys.add(node["key"])

        ntype = node.get("type")
        if ntype not in VALID_NODE_TYPES:
            errors.append(
                f"{label}：节点类型「{ntype}」无效，应为 {sorted(VALID_NODE_TYPES)}"
            )
            continue

        if not node.get("name") or node.get("_name_missing"):
            errors.append(f"{label}：缺少节点名称")

        # 审批类节点必须有审批人规则（W16：填写节点同样新增待办，也要求规则）
        if ntype in (NODE_APPROVAL, NODE_CC_OR, NODE_FILL):
            rule = node.get("approver_rule")
            if not isinstance(rule, dict):
                errors.append(f"{label}：审批节点必须配置 approver_rule")
            else:
                rtype = rule.get("type")
                if rtype not in VALID_APPROVER_RULE_TYPES:
                    errors.append(
                        f"{label}：审批人规则类型「{rtype}」无效，"
                        f"应为 {sorted(VALID_APPROVER_RULE_TYPES)}"
                    )
                if rtype == "specified_user" and not rule.get("user_ids"):
                    errors.append(f"{label}：指定审批人时必须填写 user_ids")
                if rtype == "role" and not rule.get("role"):
                    errors.append(f"{label}：按角色审批时必须填写 role")

            if ntype in (NODE_APPROVAL, NODE_CC_OR):
                need = node.get("need_all_or")
                # 未配置 = 默认或签（any），只在显式配置了才校验合法性
                if need is not None and need not in ("all", "any", "count"):
                    errors.append(
                        f"{label}：会签模式「{need}」无效，应为 all/any/count"
                    )
                if need == "count":
                    m = node.get("min_approvals")
                    if not isinstance(m, int) or m < 1:
                        errors.append(f"{label}：计数会签必须配置 min_approvals（≥1）")

            rs = node.get("reject_strategy")
            if rs is not None and rs not in ("to_previous", "to_applicant"):
                errors.append(
                    f"{label}：驳回策略「{rs}」无效，应为 to_previous/to_applicant"
                )

        # W16：审批/填写人为空处理方式校验
        if ntype in (NODE_APPROVAL, NODE_FILL):
            ea = node.get("empty_action")
            if ea is not None and ea not in VALID_EMPTY_ACTIONS:
                errors.append(
                    f"{label}：审批人为空处理「{ea}」无效，应为 terminate/auto_skip"
                )

        # 条件节点必须有合法表达式
        if ntype == NODE_CONDITION:
            cond = node.get("condition")
            expr = cond.get("expr") if isinstance(cond, dict) else None
            branches = node.get("branches")
            # W15：多条件分支模式下 condition.expr 可省略（每个 case 自带表达式）
            cases = branches.get("cases") if isinstance(branches, dict) else None
            has_cases = isinstance(cases, list) and bool(cases)
            if not expr and not has_cases:
                errors.append(f"{label}：条件节点必须配置 condition.expr 或至少一个分支条件（cases）")
            elif expr:
                try:
                    parse_expr(expr)
                except ExpressionError as exc:
                    errors.append(f"{label}：条件表达式语法错误——{exc}")
            # branches 可为空（空 = 该分支直接结束），但给了就必须是合法结构
            if branches is not None and not isinstance(branches, dict):
                errors.append(f"{label}：branches 必须是对象（true/false 或 cases/else）")
            # W15：cases 结构校验 + case 表达式语法
            if has_cases and isinstance(cases, list):
                for ci, case in enumerate(cases, 1):
                    if not isinstance(case, dict):
                        errors.append(f"{label}：第 {ci} 个分支条件必须是对象")
                        continue
                    cexpr = case.get("expr")
                    if not cexpr or not str(cexpr).strip():
                        errors.append(f"{label}：第 {ci} 个分支条件缺少表达式")
                        continue
                    try:
                        parse_expr(str(cexpr))
                    except ExpressionError as exc:
                        errors.append(
                            f"{label}：第 {ci} 个分支条件表达式语法错误——{exc}")
                    targets = case.get("targets")
                    if targets is not None and not isinstance(targets, list):
                        errors.append(f"{label}：第 {ci} 个分支条件的 targets 必须是节点 id 列表")
                # case 里配置了目标的节点 key 收集进引用校验集合
                # （独立集合，避免与节点 id 重复检查互相污染——W15 修复）
                for case in cases:
                    if isinstance(case, dict) and isinstance(case.get("targets"), list):
                        for t in case["targets"]:
                            if isinstance(t, str):
                                ref_keys.add(t)
                else_targets = branches.get("else")
                if else_targets is not None and not isinstance(else_targets, list):
                    errors.append(f"{label}：branches.else 必须是节点 id 列表")
                elif isinstance(else_targets, list):
                    for t in else_targets:
                        if isinstance(t, str):
                            ref_keys.add(t)

    node_keys |= ref_keys

    # 起点与终点（W12 用户反馈⑦：结束节点隐含，模板不再强制显式 end 节点）
    # W16：不再依赖 errors 为空——有其他错误时也要报告首节点问题（收集全部错误）
    first = nodes[0]
    if isinstance(first, dict) and first.get("type") == NODE_END:
        errors.append("第一个节点不能是结束节点")

    # W15：cases/else 分支目标的引用完整性（独立于旧 true/false 循环）
    for idx, node in enumerate(nodes):
        if not isinstance(node, dict) or node.get("type") != NODE_CONDITION:
            continue
        branches = node.get("branches") or {}
        if not isinstance(branches, dict):
            continue
        cases = branches.get("cases")
        refs: list[tuple[str, object]] = []
        if isinstance(cases, list):
            for ci, case in enumerate(cases, 1):
                if isinstance(case, dict):
                    for t in (case.get("targets") or []):
                        refs.append((f"分支条件 {ci}", t))
            for t in (branches.get("else") or []):
                refs.append(("兜底分支", t))
        for where, t in refs:
            if isinstance(t, str) and t not in real_keys:
                errors.append(
                    f"第 {idx + 1} 个节点：{where}指向不存在的节点「{t}」")

    # 引用完整性：条件分支指向的节点必须存在
    for idx, node in enumerate(nodes):
        if not isinstance(node, dict) or node.get("type") != NODE_CONDITION:
            continue
        branches = node.get("branches") or {}
        if not isinstance(branches, dict):
            continue
        for side, targets in branches.items():
            if not isinstance(targets, list):
                errors.append(f"第 {idx + 1} 个节点：branches.{side} 必须是节点 id 列表")
                continue
            for t in targets:
                if not isinstance(t, str):
                    continue  # W15：cases 结构在上方已单独校验
                if t not in node_keys:
                    errors.append(
                        f"第 {idx + 1} 个节点：branches.{side} 指向不存在的节点「{t}」"
                    )

    return errors


def validate_business_type(business_type: str) -> None:
    """业务类型必须在 IDEA.md 要求的 10 类场景内。"""
    if business_type not in BUSINESS_TYPES:
        raise TemplateValidationError(
            f"业务类型「{business_type}」无效，应为 {sorted(BUSINESS_TYPES)}"
        )


def build_dedup_key(instance_id: int, node_key: str, assignee_id: int) -> str:
    """待办去重键（INV-031：同一实例同一节点同一审批人只产生一条待办）。"""
    return f"{instance_id}:{node_key}:{assignee_id}"