"""薪资项编排与算薪流水线。

对应 docs/design/payroll-engine.md §4（DSL 安全）与 §5（计算流水线）。

两条不可妥协的约束：
1. **绝不 eval 管理员输入的公式**——公式走 W2 已验证的受限表达式引擎。
2. **依赖图必须无环**——有环意味着算不出值。必须在**发布时**拒绝，
   不能等到算薪时才崩（那时 HR 已经按错误的结构配置了一轮）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from app.services.expr import ExpressionError, evaluate, evaluate_expression, parse

# 金额上限：|x| < 10,000,000（设计文档 §4.4 第 7 条）
MAX_SALARY_AMOUNT = Decimal("10000000")
SICK_LEAVE_ADJUSTMENT = 'sick_leave_adjustment'


class PayrollRuleError(Exception):
    """薪资规则配置错误（fail-safe：发布时阻断，不带病上线）。"""


def q2(v: Decimal) -> Decimal:
    return v.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


# ---------- 字段白名单 ----------
# 公式只能引用这些变量。**白名单制**：新增字段必须显式登记，
# 否则 HR 拼错字段名会在发布校验期就被发现，而不是算薪时变成 0。
FIELD_SPECS: dict[str, str] = {
    # 员工薪资档案
    "base_salary": "基本工资",
    "position_salary": "岗位工资",
    "meal_allowance": "餐补",
    "performance_bonus": "绩效奖金",
    # 考勤（由 daily_attendance 汇总）
    "standard_days": "应出勤天数",
    "actual_days": "实出勤天数",
    "standard_minutes": "应出勤分钟",
    "actual_minutes": "实出勤分钟",
    "workday_ot_minutes": "工作日加班分钟",
    "restday_ot_minutes": "休息日加班分钟",
    "holiday_ot_minutes": "法定加班分钟",
    "absent_days": "旷工天数",
    "absent_minutes": "已核定旷工分钟",
    "leave_days": "请假天数",
    "late_minutes": "迟到分钟",
    # 社保公积金
    "si_employee": "社保个人合计",
    "hf_employee": "公积金个人合计",
    "si_employer": "社保单位合计",
    "hf_employer": "公积金单位合计",
    "si_base": "社保申报基数",
    "hf_base": "公积金申报基数",
    # 口径参数（可配置）
    "standard_workdays": "月工作日",
    "daily_work_hours": "每日标准工时",
    "monthly_salary_days": "月计薪天数（加班费基数）",
    "workday_ot_rate": "工作日加班倍率",
    "restday_ot_rate": "休息日加班倍率",
    "holiday_ot_rate": "法定加班倍率",
    # 在册天数
    "employed_days": "当月在册天数",
    "calendar_days": "当月自然天数",
    # 派生金额（由系统按考勤算出，供公式引用）
    "daily_rate": "日薪",
    "hourly_rate": "时薪",
    "workday_ot_pay": "工作日加班费",
    "restday_ot_pay": "休息日加班费",
    "holiday_ot_pay": "法定节假日加班费",
    "total_ot_pay": "加班费合计",
    "total_ot_minutes": "加班分钟合计",
    "comprehensive_overtime_minutes": "综合工时结清转工资分钟",
    "early_leave_minutes": "早退分钟",
    "leave_minutes": "请假分钟",
    "missing_punch_days": "缺卡天数",
    "annual_salary": "年薪",
    "annual_payment": "年度集中发放金额",
    "annual_prior_repayment": "以前待扣款本期扣回",
    "annual_overpayment_repayment": "年度多发款本期扣回",
    "annual_recovery_refund": "年度多收款本期退还",
    "annual_monthly_basis": "年度方案日常计薪月基数",
    "piecework_pay": "已审核计件金额",
    SICK_LEAVE_ADJUSTMENT: "病假工资差额",
    # 其他
    "attendance_factor": "出勤折算系数",
}


@dataclass
class SalaryItem:
    """一个薪资项。"""

    code: str
    name: str
    formula: str
    # income收入 / deduction扣款 / statistical统计展示 / tax税
    #
    # 重要：汇总项（如"应发工资""实发工资"）必须用 statistical。
    # 若标成 income，它把子项相加的同时自身又被计入合计，
    # gross 会重复累加子项——这是最容易犯也最难发现的错误。
    item_type: str = "income"
    calc_order: int = 0
    # 是否计入应税收入
    taxable: bool = True
    # 是否计入社保/公积金基数
    si_base_flag: bool = False
    hf_base_flag: bool = False
    # 是否允许负数（如调整项冲回）
    allow_negative: bool = False


@dataclass
class CalcContext:
    """计算上下文：字段值 + 已算出的薪资项金额。"""

    fields: dict[str, Decimal] = field(default_factory=dict)
    items: dict[str, Decimal] = field(default_factory=dict)

    def variable(self, name: str) -> Decimal:
        # 薪资项金额与字段合并为统一命名空间，公式里用裸变量名引用
        return self.fields.get(name, Decimal("0"))


def collect_references(formula: str) -> set[str]:
    """提取公式引用的变量名（字段或薪资项）。

    注意：本项目的表达式引擎**不支持字符串字面量**，因此不存在
    `item('X')` / `field('x')` 这类写法，引用一律用裸变量名。
    用受限解析器提取而非正则——正则无法可靠处理嵌套结构。
    """
    names: set[str] = set()
    node = parse(formula)
    _walk_vars(node, names)
    return names


def _walk_vars(node, out: set[str]) -> None:
    """遍历 AST，收集全部变量引用名。"""
    if isinstance(node, tuple):
        if node and node[0] == "var":
            out.add(str(node[1]))
        else:
            for part in node[1:]:
                _walk_vars(part, out)
    elif isinstance(node, list):
        for x in node:
            _walk_vars(x, out)


def validate_item(item: SalaryItem, all_codes: set[str]) -> None:
    """发布前静态校验：语法正确 + 引用的名字都能解析。

    公式里的裸变量既可能是**字段**（如 base_salary）也可能是**薪资项**
    （如 GROSS）。只有两者都不是的名字才是引用缺失——
    否则会把所有字段引用误报为"不存在的薪资项"。
    """
    if not item.code:
        raise PayrollRuleError("薪资项编码不能为空")

    try:
        refs = collect_references(item.formula)
    except ExpressionError as e:
        raise PayrollRuleError(f"薪资项「{item.name}」公式语法错误：{e}")

    known = all_codes | set(FIELD_SPECS.keys())
    missing = refs - known
    if missing:
        raise PayrollRuleError(
            f"薪资项「{item.name}」引用了无法解析的名称：{sorted(missing)}。"
            f"请检查拼写，或确认该薪资项已创建。"
        )


def _edit_distance(a: str, b: str) -> int:
    """Levenshtein 距离（两行 DP，字段名很短，无需优化）。"""
    if a == b:
        return 0
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _closest_field(name: str) -> str | None:
    """找出与 name 最接近的合法字段名。

    子串匹配救不了"少打一个字母"这类笔误（base_salay 与 base_salary
    互不包含，服务器实测发现），因此用编辑距离。
    阈值取 3 且不超过名字长度的一半——太远就没有参考价值了。
    """
    best, best_d = None, 99
    for k in FIELD_SPECS:
        d = _edit_distance(name, k)
        if d < best_d:
            best, best_d = k, d
    limit = min(3, max(1, len(name) // 2))
    return best if best_d <= limit else None


def validate_fields(item: SalaryItem, all_codes: set[str] | None = None) -> None:
    """校验公式引用的变量都在字段白名单或已声明薪资项内。

    白名单外的名字在求值时会变成 0——那会让 HR 拼错字段后
    **静默算成 0**，因此必须在发布时拦住并给出近似提示。

    公式可以引用其他薪资项（同样是裸变量名），因此 all_codes 里的
    编码不视为未知。
    """
    try:
        unknown = collect_references(item.formula)
    except ExpressionError as e:
        raise PayrollRuleError(f"薪资项「{item.name}」公式语法错误：{e}")

    known = set(FIELD_SPECS.keys()) | set(all_codes or set())
    bad = unknown - known
    if bad:
        suggestion: dict[str, str] = {}
        for b in bad:
            best = _closest_field(b)
            if best:
                suggestion[b] = f"{best}（{FIELD_SPECS[best]}）"
        extra = (
            f"你是否想用：{suggestion}"
            if suggestion
            else f"可用字段：{sorted(FIELD_SPECS)[:8]} …（共 {len(FIELD_SPECS)} 个）"
        )
        raise PayrollRuleError(
            f"薪资项「{item.name}」引用了未知变量：{sorted(bad)}。{extra}"
        )


def piecework_item(items: list[SalaryItem]) -> SalaryItem | None:
    try:
        references = {i.code: collect_references(i.formula) for i in items}
    except ExpressionError:
        raise PayrollRuleError('工资公式无法核对，请修正公式并重新试算后再锁定') from None
    direct = [i for i in items if 'piecework_pay' in references[i.code]]
    if not direct:
        return None
    if len(direct) != 1 or direct[0].item_type != 'income' or direct[0].formula.strip() != 'piecework_pay':
        raise PayrollRuleError('请将已审核计件金额单独设为一个收入项目，公式直接选择该金额，不要再次按出勤比例折减')
    item = direct[0]
    affected = {item.code}
    for _ in items:
        for row in items:
            if references[row.code] & affected:
                affected.add(row.code)
    if any(i.code in affected and i.code != item.code and i.item_type == 'income' for i in items):
        raise PayrollRuleError('其他收入项目再次包含计件金额，会重复发放，请把合计项目设为仅统计或修改公式')
    return item


def comprehensive_hours_item(items: list[SalaryItem]) -> SalaryItem | None:
    field = 'comprehensive_overtime_minutes'
    if not any(field in item.formula for item in items):
        return None
    try:
        references = {item.code: collect_references(item.formula) for item in items}
    except ExpressionError:
        raise PayrollRuleError('工资公式无法核对，请修正后重新试算。') from None
    direct = [item for item in items if field in references[item.code]]
    if not direct:
        return None
    if len(direct) != 1 or direct[0].item_type != 'income':
        raise PayrollRuleError('请用一个收入薪资项目计算综合工时结清的加班费。')
    item = direct[0]
    affected = {item.code}
    for _ in items:
        affected.update(code for code, names in references.items() if names & affected)
    if any(row.code in affected and row.code != item.code and row.item_type == 'income' for row in items):
        raise PayrollRuleError('其他收入项目重复引用综合工时结清金额，请核对薪资公式。')
    return item


def sick_leave_adjustment_item(items: list[SalaryItem]) -> SalaryItem | None:
    if not any(SICK_LEAVE_ADJUSTMENT in item.formula for item in items):
        return None
    references = {item.code: collect_references(item.formula) for item in items}
    direct = [item for item in items if SICK_LEAVE_ADJUSTMENT in references[item.code]]
    if not direct:
        return None
    item = direct[0]
    if (len(direct) != 1 or item.item_type != 'income' or not item.allow_negative
            or item.formula.strip() != SICK_LEAVE_ADJUSTMENT):
        raise PayrollRuleError('请将病假工资差额单列为允许负数的收入项目，公式直接选择病假工资差额。')
    affected = {item.code}
    for _ in items:
        affected.update(code for code, names in references.items() if names & affected)
    if any(row.code in affected and row.code != item.code and row.item_type != 'statistical' for row in items):
        raise PayrollRuleError('其他计薪项目又使用了病假工资差额，请将合计项目改为仅统计，避免重复补扣。')
    return item


def validate_graph(items: list[SalaryItem]) -> list[SalaryItem]:
    """校验依赖图并返回**拓扑序**。

    有环必须拒绝发布——有环的公式算不出值，
    等到算薪时才发现会让整批工资都算不出来。
    """
    codes = {i.code for i in items}
    by_code = {i.code: i for i in items}

    for i in items:
        validate_item(i, codes)
        validate_fields(i, codes)

    piecework_item(items)
    comprehensive_hours_item(items)
    sick_leave_adjustment_item(items)

    # Kahn 拓扑排序。依赖只包含**薪资项之间**的引用——
    # 字段是外部输入，不构成项间依赖。
    deps: dict[str, set[str]] = {
        i.code: collect_references(i.formula) & codes for i in items
    }
    dependents: dict[str, list[str]] = {i.code: [] for i in items}
    for code, refs in deps.items():
        for r in refs:
            if r in dependents:
                dependents[r].append(code)

    # calc_order 作为次级排序依据，保证同层顺序稳定可预期
    ordered = sorted(items, key=lambda i: (i.calc_order, i.code))
    result: list[SalaryItem] = []
    remaining = dict.fromkeys(deps)
    ready = [c for c, d in deps.items() if not d]

    while ready:
        ready.sort(key=lambda c: (by_code[c].calc_order, c))
        code = ready.pop(0)
        result.append(by_code[code])
        for dep in dependents.get(code, []):
            deps[dep].discard(code)
            if not deps[dep] and dep in remaining:
                ready.append(dep)
        remaining.pop(code, None)

    if remaining:
        cycle = sorted(remaining)
        raise PayrollRuleError(
            f"薪资项依赖存在循环：{cycle}。循环依赖无法计算，请在发布前修正。"
        )

    # 拓扑序必须与 calc_order 一致性检查（可自动重排，仅提示）
    return result


@dataclass
class ItemResult:
    """单个薪资项的计算结果（可解释）。"""

    code: str
    name: str
    amount: Decimal
    formula: str
    item_type: str

    @property
    def counted(self) -> bool:
        """是否计入合计。statistical 项只展示，不参与汇总。"""
        return self.item_type in ("income", "deduction")

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "name": self.name,
            "amount": str(self.amount),
            "formula": self.formula,
            "item_type": self.item_type,
        }


@dataclass
class PayrollSummary:
    """某人当月工资汇总。"""

    gross_pay: Decimal
    deduction: Decimal
    si_employee: Decimal
    hf_employee: Decimal
    taxable_income: Decimal
    tax: Decimal
    net_pay: Decimal
    items: list[ItemResult]

    def to_dict(self) -> dict:
        return {
            "gross_pay": str(self.gross_pay),
            "deduction": str(self.deduction),
            "si_employee": str(self.si_employee),
            "hf_employee": str(self.hf_employee),
            "taxable_income": str(self.taxable_income),
            "tax": str(self.tax),
            "net_pay": str(self.net_pay),
            "items": [i.to_dict() for i in self.items],
        }


def _tail_formula(node, fixed_values, prorating_names):
    """仅替换直接发放的月底薪；按出勤折算的部分仍用完整月薪。"""
    operator = node[0]
    if operator == 'var' and node[1] in fixed_values:
        return ('num', fixed_values[node[1]])
    if operator == 'binary':
        _, op, left, right = node
        if op not in ('+', '-', '*', '/'):
            return node
        if op in ('*', '/'):
            references = set()
            _walk_vars(node, references)
            if references & prorating_names:
                return node
        return (operator, op, _tail_formula(left, fixed_values, prorating_names),
                _tail_formula(right, fixed_values, prorating_names))
    if operator == 'call':
        _, name, arguments = node
        return (operator, name, [argument if name == 'IF' and i == 0 else
                _tail_formula(argument, fixed_values, prorating_names) for i, argument in enumerate(arguments)])
    if operator == 'neg':
        return (operator, _tail_formula(node[1], fixed_values, prorating_names))
    return node


def run_payroll(
    items: list[SalaryItem], fields: dict, tax: Decimal | None = None, *,
    item_overrides: dict[str, Decimal] | None = None, allow_intermediate_negative_net: bool = False,
) -> PayrollSummary:
    """按拓扑序执行全部薪资项并汇总。

    tax 由调用方传入（个税引擎单独算，避免这里重复实现税率表）。
    年度待扣分配前的中间计算可以暂时为负，分配后的工资仍须通过实发检查。
    """
    ordered = validate_graph(items)
    item_overrides=item_overrides or {}
    if set(item_overrides)-{i.code for i in items}:
        raise PayrollRuleError('实际扣回项目与工资方案不一致，请重新核对')

    ctx = CalcContext(
        fields={k: Decimal(str(v)) for k, v in fields.items()},
    )
    # 字段与已算出的薪资项合并为统一命名空间，供后续项引用
    variables: dict[str, Decimal] = dict(ctx.fields)

    tail_values = {'base_salary': ctx.fields['_fixed_tail_pay']} if '_fixed_tail_pay' in ctx.fields else {}
    prorating_names = {'attendance_factor', 'actual_days', 'actual_minutes', 'employed_days', 'standard_days',
                       'standard_minutes', 'calendar_days', 'standard_workdays', 'monthly_salary_days',
                       'daily_work_hours', 'absent_minutes', 'absent_days', 'leave_minutes'}
    results: list[ItemResult] = []
    from app.services.payroll_segment_proration import AMOUNT, REVIEW, GROSS, DEDUCTION, FORMULA_ROUNDING, transform
    segment_amount = ctx.fields.get(AMOUNT)
    preserve_rounding = bool(ctx.fields.get(FORMULA_ROUNDING))
    bases, factors = {'base_salary'}, {'attendance_factor'}
    shadows, dependencies, unresolved = {}, {}, set()
    segmented_income = False
    for item in ordered:
        variables.update(ctx.items)
        try:
            raw = evaluate_expression(item.formula, variables)
            node = parse(item.formula) if segment_amount is not None and item.item_type in ('income','statistical') else None
            segment_node = node
            if segment_amount is not None and item.item_type in ('income','statistical'):
                segment_node, _, unsafe = transform(node,segment_amount,bases,factors,shadows,dependencies,unresolved,variables)
                if item.item_type == 'income':
                    if segment_node != node:
                        segmented_income = True
                        if segment_amount < 0:
                            base, deduction = ctx.fields.get(GROSS,Decimal(0)),ctx.fields.get(DEDUCTION,Decimal(0))
                            raise PayrollRuleError(f'薪资项「{item.name}」在职期间应发{q2(base)}元，考勤扣款{q2(deduction)}元，超过可发{q2(-segment_amount)}元。普通月薪不足部分请由薪资专员核定，原工资保留。')
                    if unsafe and ctx.fields.get(REVIEW,Decimal(0)):
                        raise PayrollRuleError(f'薪资项「{item.name}」的出勤折算无法按发生日工资标准对应。请由薪资专员先核对这个项目，本次未覆盖原工资。')
                    if not preserve_rounding:
                        raw = evaluate(segment_node,variables)
                else:
                    used = collect_references(item.formula)
                    dependencies[item.code] = set().union(*(dependencies.get(name,{name}) for name in used)) if used else set()
                    if unsafe:
                        unresolved.add(item.code)
                    elif segment_node != node:
                        alternative = evaluate(segment_node,variables)
                        shadows[item.code] = q2(Decimal(0) if alternative is None else Decimal(int(alternative))
                            if isinstance(alternative,bool) else Decimal(str(alternative)))
                    if node[0] == 'var' and node[1] in bases: bases.add(item.code)
                    if node[0] == 'var' and node[1] in factors: factors.add(item.code)
            if tail_values and item.item_type in ('income', 'statistical'):
                references = collect_references(item.formula)
                if references & tail_values.keys():
                    adjusted = evaluate(_tail_formula(segment_node if item.item_type == 'income' and segment_node is not None
                        else node if node is not None else parse(item.formula), tail_values, prorating_names), variables)
                    if item.item_type == 'income':
                        raw = adjusted
                    elif adjusted != raw:
                        tail_values[item.code] = q2(Decimal(adjusted))
                if item.item_type == 'statistical' and references & prorating_names:
                    prorating_names.add(item.code)
        except ExpressionError as e:
            raise PayrollRuleError(
                f"薪资项「{item.name}」求值失败：{e}。"
                f"公式：{item.formula}。"
                f"若该字段本月本就应为 0，请在计算入参中显式传 0。"
            ) from e

        if raw is None:
            amount = Decimal("0")
        elif isinstance(raw, bool):
            amount = Decimal("1") if raw else Decimal("0")
        else:
            try:
                amount = Decimal(str(raw))
            except Exception as e:  # noqa: BLE001
                raise PayrollRuleError(
                    f"薪资项「{item.name}」结果不是数值：{raw!r}"
                ) from e

        if abs(amount) >= MAX_SALARY_AMOUNT:
            raise PayrollRuleError(
                f"薪资项「{item.name}」金额 {amount} 超出合理区间 "
                f"(±{MAX_SALARY_AMOUNT})，请检查公式"
            )

        if amount < 0 and not item.allow_negative:
            raise PayrollRuleError(
                f"薪资项「{item.name}」算得负数 {amount}，"
                f"该项不允许负数。请检查公式，或将其标记为允许负数（用于冲回/调整项）。"
            )

        amount = q2(amount)
        if item.code in item_overrides:
            actual=item_overrides[item.code]
            if not isinstance(actual,Decimal) or not actual.is_finite() or not 0<=actual<=amount or item.item_type!='deduction' or actual!=q2(actual):
                raise PayrollRuleError('本期实际扣回金额无法核对，请重新试算')
            amount=actual
        ctx.items[item.code] = amount
        variables[item.code] = amount
        results.append(
            ItemResult(
                code=item.code, name=item.name, amount=amount,
                formula=item.formula, item_type=item.item_type,
            )
        )

    # 只有 income 项计入合计。汇总项（如"应发工资"）应标记为
    # statistical——否则它把子项加进来的同时又被计一次，
    # gross 会重复累加（20000+60 → 又 +60 = 20120，服务器实测发现）。
    income = sum(
        (r.amount for r in results if r.item_type == "income"), Decimal("0")
    )
    deduction = sum(
        (r.amount for r in results if r.item_type == "deduction"), Decimal("0")
    )
    # 应税收入：income 中 taxable 为真的部分（statistical 项永不计入）
    taxable_income = sum(
        (ctx.items[item.code] for item in ordered if item.item_type == "income" and item.taxable), Decimal("0")
    )
    si_employee = Decimal(str(fields.get("si_employee", 0)))
    hf_employee = Decimal(str(fields.get("hf_employee", 0)))
    tax_amount = Decimal(str(tax)) if tax is not None else Decimal("0")

    net = income - deduction - tax_amount
    if segmented_income and net < 0 and not allow_intermediate_negative_net:
        raise PayrollRuleError(f'本期应发{q2(income)}元，扣款{q2(deduction)}元，个税{q2(tax_amount)}元，超过可发{q2(-net)}元。普通月薪不足部分请由薪资专员核定，原工资保留。')

    return PayrollSummary(
        gross_pay=q2(income),
        deduction=q2(deduction),
        si_employee=q2(si_employee),
        hf_employee=q2(hf_employee),
        taxable_income=q2(taxable_income),
        tax=q2(tax_amount),
        net_pay=q2(net),
        items=results,
    )
