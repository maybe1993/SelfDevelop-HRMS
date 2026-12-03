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
from app.services.approval_due_reminders import valid_due_reminder

BUSINESS_TYPE_LABELS: dict[str, str] = {
    "leave": "请假", "overtime": "加班", "makeup": "补卡",
    "business_trip": "出差", "outing": "外出", "compensatory": "调休",
    "regular": "转正", "transfer": "调动", "resign": "离职",
    "contract": "合同", "salary_adjust": "薪资调整",
    "schedule_change": "排班变更", "si_change": "社保变更", "training": "培训报名",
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


def _person_id(value):
    # 旧模板里有保存成数字文本的账号编号。
    if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 10:
        value = int(value)
    return value if type(value) is int and 0 < value <= 2_147_483_647 else None


def _check_condition(node, label, idx, positions, errors, *, canvas):
    def expression(value, name):
        if not isinstance(value, str) or not value.strip():
            errors.append(f"{label}的{name}缺少表达式，请填写判断条件。")
            return
        try:
            parse_expr(value)
        except ExpressionError:
            errors.append(f"{label}的{name}语法错误，请检查条件中的比较方式、数字和括号。")

    def targets(values, name):
        if not isinstance(values, list):
            errors.append(f"{label}的{name}设置不完整，请重新选择后续步骤。")
            return
        for value in values:
            if not isinstance(value, str) or value not in positions:
                errors.append(f"{label}的{name}指向不存在的节点，请重新选择后续步骤。")
            elif not canvas and positions[value] <= idx:
                errors.append(f"{label}的{name}只能指向后面的步骤，请调整顺序。")

    branches = node.get("branches")
    if branches is None:
        branches = {}
    if not isinstance(branches, dict):
        errors.append(f"{label}的分支设置不完整，请重新选择条件和后续步骤。")
        return
    if "parallel" in branches and type(branches["parallel"]) is not bool:
        errors.append(f"{label}请选择多条条件同时满足时是否一起办理。")
    if "cases" in branches or "else" in branches:
        if set(branches) - {"cases", "else", "parallel"}:
            errors.append(f"{label}混用了不同的分支设置，请重新选择各条件的后续步骤。")
        cases = branches.get("cases")
        if not isinstance(cases, list) or not cases:
            errors.append(f"{label}请至少填写一个分支条件。")
        else:
            for i, case in enumerate(cases, 1):
                name = f"第 {i} 个条件"
                if not isinstance(case, dict):
                    errors.append(f"{label}的{name}填写不完整，请重新设置。")
                    continue
                expression(case.get("expr"), name)
                targets(case.get("targets", []), name)
        targets(branches.get("else", []), "其他情况")
    else:
        if set(branches) - {"true", "false", "parallel"}:
            errors.append(f"{label}的分支类型无法识别，请重新选择后续步骤。")
        cond = node.get("condition")
        expression(cond.get("expr") if isinstance(cond, dict) else None, "判断条件")
        targets(branches.get("true", []), "满足条件时")
        targets(branches.get("false", []), "不满足条件时")


def validate_definition(definition: object) -> list[str]:
    """保存与发布采用相同的步骤检查。保留旧模板的编号和空分支结束语义。"""
    from app.services.approval_canvas_layout import is_canvas_definition, layout
    canvas = is_canvas_definition(definition)
    raw = definition.get("nodes") if isinstance(definition, dict) else None
    if not isinstance(raw, list) or not raw:
        return ["请至少添加一个审批流程步骤。"]
    nodes = [_normalize_node(n, i) if isinstance(n, dict) else {} for i, n in enumerate(raw)]
    positions = {}
    errors = []
    for idx, node in enumerate(nodes):
        key = node.get("id")
        if not isinstance(key, str) or not key.strip():
            errors.append(f"第 {idx+1} 个步骤缺少有效的步骤编号。")
        elif key in positions:
            errors.append(f"第 {idx+1} 个步骤与前面的步骤编号重复，请重新设置。")
        else:
            positions[key] = idx
    for idx, node in enumerate(nodes):
        label = f"第 {idx+1} 个步骤"
        ntype = node.get("type")
        if not isinstance(ntype, str) or ntype not in VALID_NODE_TYPES:
            errors.append(f"{label}的类型无法识别，请重新选择步骤类型。")
            continue
        if node.get("_name_missing") or not isinstance(node.get("name"), str) or not node["name"].strip():
            errors.append(f"{label}请填写步骤名称。")
        if "due_reminder" in node:
            if ntype != NODE_APPROVAL:
                errors.append(f"{label}只有审批节点可以设置超时提醒。")
            elif not valid_due_reminder(node["due_reminder"]):
                errors.append(f"{label}的超时提醒需要填写正整数的时限、间隔和提醒次数。时限和间隔按分钟填写。")
        if ntype == NODE_CONDITION:
            _check_condition(node, label, idx, positions, errors, canvas=canvas)
        if canvas and ntype == NODE_NOTIFY:
            rule = node.get("approver_rule")
            members = rule.get("user_ids") if isinstance(rule, dict) and rule.get("type") == "specified_user" else None
            ids = [_person_id(value) for value in members] if isinstance(members, list) else []
            if not ids or None in ids or len(ids) != len(set(ids)):
                errors.append(f"{label}请从名单中选择通知收件人，每人只选一次。")
            continue
        if ntype not in (NODE_APPROVAL, NODE_CC_OR, NODE_FILL):
            continue
        rule = node.get("approver_rule")
        rule = rule if isinstance(rule, dict) else {}
        rtype = rule.get("type")
        selected_count = None
        if not rule:
            errors.append(f"{label}请选择审批人。")
        elif not isinstance(rtype, str) or rtype not in VALID_APPROVER_RULE_TYPES:
            errors.append(f"{label}的审批人规则类型无法识别，请重新选择。")
        elif rtype == "specified_user":
            raw_ids = rule.get("user_ids")
            ids = [_person_id(v) for v in raw_ids] if isinstance(raw_ids, list) else []
            if not ids or None in ids:
                errors.append(f"{label}请从人员名单中选择有效的审批人。")
            elif len(set(ids)) != len(ids):
                errors.append(f"{label}有重复的审批人，请每人只选一次。")
            else:
                selected_count = len(ids)
        elif rtype == "role" and not rule.get("role"):
            errors.append(f"{label}请选择负责审批的角色。")
        elif rtype == "position" and not _person_id(rule.get("position_id")):
            errors.append(f"{label}请选择负责审批的职位。")
        if ntype in (NODE_APPROVAL, NODE_CC_OR):
            mode = node.get("need_all_or")
            if mode is not None and mode not in ("all", "any", "count"):
                errors.append(f"{label}的会签模式无效，请选择一人、全部或指定人数同意。")
            if mode == "count":
                needed = node.get("min_approvals")
                if type(needed) is not int or needed < 1:
                    errors.append(f"{label}的同意人数必须填写大于零的整数。")
                elif selected_count is not None and needed > selected_count:
                    errors.append(f"{label}只选了 {selected_count} 名审批人，无法达到 {needed} 人同意。请调整人数或增加审批人。")
        if node.get("reject_strategy") not in (None, "to_previous", "to_applicant"):
            errors.append(f"{label}请选择驳回后退给上一步还是申请人。")
        if ntype in (NODE_APPROVAL, NODE_FILL) and node.get("empty_action") not in (None,"terminate","auto_skip"):
            errors.append(f"{label}请选择找不到审批人时终止流程还是跳过此步。")
    if nodes[0].get("type") == NODE_END:
        errors.append("第一个节点不能是结束节点。")
    if canvas and not errors:
        try:
            layout(raw)
        except ValueError as exc:
            errors.append(str(exc))
    return errors


def named_approvers(definition):
    """校验成功后提取真正采用的指定账号；角色、职位和主管在提交申请时确定。"""
    result = {}
    for idx, original in enumerate(definition["nodes"]):
        node = _normalize_node(original, idx)
        rule = node.get("approver_rule") or {}
        named = node["type"] in (NODE_APPROVAL, NODE_CC_OR, NODE_FILL)
        if node["type"] == NODE_NOTIFY:
            from app.services.approval_canvas_layout import is_canvas_definition
            named = is_canvas_definition(definition)
        if named and rule.get("type") == "specified_user":
            result[idx + 1] = {_person_id(value) for value in rule["user_ids"]}
    return result


def validate_business_type(business_type: str) -> None:
    """业务类型必须在 IDEA.md 要求的 10 类场景内。"""
    if business_type not in BUSINESS_TYPES:
        raise TemplateValidationError(
            "请选择系统支持的申请类型。"
        )


def build_dedup_key(instance_id: int, node_key: str, assignee_id: int) -> str:
    """待办去重键（INV-031：同一实例同一节点同一审批人只产生一条待办）。"""
    return f"{instance_id}:{node_key}:{assignee_id}"
