"""薪资项编排与算薪流水线测试。

数值手工核算复核。重点是几类"看起来对但会算错钱"的陷阱：
- 汇总项标成 income → gross 重复累加子项
- 循环依赖 → 整批工资算不出来
- 负数/超大金额 → 必须发布期拦住
"""
from decimal import Decimal as D

import pytest

from app.services.payroll_calc import (
    FIELD_SPECS,
    MAX_SALARY_AMOUNT,
    PayrollRuleError,
    SalaryItem,
    collect_references,
    run_payroll,
    validate_fields,
    validate_graph,
)


def item(code, formula, **kw):
    kw.setdefault("name", code)
    return SalaryItem(code=code, formula=formula, **kw)


def test_taxable_income_respects_flags_without_changing_gross_or_double_counting_totals():
    summary = run_payroll([
        item("BASE", "100000", taxable=True),
        item("FREE", "20000", taxable=False),
        item("TOTAL", "BASE + FREE", item_type="statistical", taxable=True),
        item("SIHF", "600", item_type="deduction"),
    ], {}, tax=D("6920"))
    assert summary.gross_pay == D("120000")
    assert summary.taxable_income == D("100000")
    assert summary.deduction == D("600") and summary.net_pay == D("112480")


FIELDS = {
    "base_salary": D("20000"),
    "si_employee": D("1750"),
    "actual_minutes": D("60"),
}


class TestCollectReferences:
    def test_single_var(self):
        assert collect_references("base_salary") == {"base_salary"}

    def test_two_vars(self):
        assert collect_references("base_salary + OT") == {"base_salary", "OT"}

    def test_nested_call(self):
        assert collect_references("ROUND(MIN(a, b), 2)") == {"a", "b"}

    def test_no_vars(self):
        assert collect_references("100") == set()

    def test_repeated_var_deduped(self):
        assert collect_references("a + a + a") == {"a"}


class TestFieldValidation:
    def test_known_field_ok(self):
        validate_fields(item("X", "base_salary"))

    def test_unknown_field_rejected(self):
        """拼错字段名必须拦下——否则求值时静默变 0。"""
        with pytest.raises(PayrollRuleError) as e:
            validate_fields(item("X", "base_salay"))
        assert "base_salay" in str(e.value)

    def test_similar_field_suggested(self):
        """少打一个字母也要给出建议（服务器实测：原先永不触发）。

        base_salay 与 base_salary 互不包含，子串匹配救不了这种笔误，
        必须用编辑距离。
        """
        with pytest.raises(PayrollRuleError) as e:
            validate_fields(item("X", "base_salay"))
        assert "base_salary" in str(e.value)
        assert "基本工资" in str(e.value), "建议应附字段中文说明"

    def test_suggestion_for_transposed_letters(self):
        with pytest.raises(PayrollRuleError) as e:
            validate_fields(item("X", "si_emplyee"))
        assert "si_employee" in str(e.value)

    def test_no_suggestion_for_unrelated_name(self):
        """完全不像的字段名不该硬凑建议，改而列出可用字段。"""
        with pytest.raises(PayrollRuleError) as e:
            validate_fields(item("X", "zzzz"))
        msg = str(e.value)
        assert "你是否想用" not in msg
        assert "可用字段" in msg

    def test_item_reference_allowed(self):
        """引用其他薪资项不应被当作未知字段。"""
        validate_fields(item("X", "base_salary + OT"), {"OT"})

    def test_all_field_specs_documented(self):
        """字段白名单每一项都要有中文说明，便于前端提示。"""
        for k, v in FIELD_SPECS.items():
            assert v, f"字段 {k} 缺少说明"


class TestEditDistanceSuggestion:
    def test_identical_is_zero(self):
        from app.services.payroll_calc import _edit_distance
        assert _edit_distance("abc", "abc") == 0

    def test_one_insertion(self):
        from app.services.payroll_calc import _edit_distance
        assert _edit_distance("base_salary", "base_salay") == 1

    def test_transposition(self):
        from app.services.payroll_calc import _edit_distance
        assert _edit_distance("abc", "acb") == 2

    def test_closest_returns_none_when_too_far(self):
        from app.services.payroll_calc import _closest_field
        assert _closest_field("zzzz") is None

    def test_closest_finds_typo(self):
        from app.services.payroll_calc import _closest_field
        assert _closest_field("base_salay") == "base_salary"


class TestGraphValidation:
    def test_linear_chain(self):
        items = [
            item("C", "B + 1", calc_order=30),
            item("A", "base_salary", calc_order=10),
            item("B", "A + 1", calc_order=20),
        ]
        order = [i.code for i in validate_graph(items)]
        assert order == ["A", "B", "C"], "依赖项必须排在被依赖项之后"

    def test_cycle_rejected(self):
        """循环依赖会让整批工资算不出来，必须发布期拒绝。"""
        items = [item("A", "B"), item("B", "A")]
        with pytest.raises(PayrollRuleError) as e:
            validate_graph(items)
        assert "循环" in str(e.value)

    def test_self_reference_rejected(self):
        with pytest.raises(PayrollRuleError):
            validate_graph([item("A", "A + 1")])

    def test_three_node_cycle_rejected(self):
        items = [item("A", "C"), item("B", "A"), item("C", "B")]
        with pytest.raises(PayrollRuleError):
            validate_graph(items)

    def test_missing_item_rejected(self):
        with pytest.raises(PayrollRuleError):
            validate_graph([item("A", "NOT_EXIST")])

    def test_field_not_treated_as_item(self):
        """字段名不是薪资项，不能报"不存在的薪资项"。"""
        items = [item("A", "base_salary + performance_bonus")]
        order = [i.code for i in validate_graph(items)]
        assert order == ["A"]

    def test_calc_order_breaks_ties(self):
        """同层无依赖时按 calc_order 稳定排序，结果可预期。"""
        items = [
            item("Z", "1", calc_order=10),
            item("A", "2", calc_order=5),
        ]
        order = [i.code for i in validate_graph(items)]
        assert order == ["A", "Z"]

    def test_diamond_dependency(self):
        items = [
            item("TOP", "L + R", calc_order=40),
            item("L", "BASE", calc_order=10),
            item("R", "BASE * 2", calc_order=20),
            item("BASE", "base_salary", calc_order=5),
        ]
        order = [i.code for i in validate_graph(items)]
        assert order.index("BASE") < order.index("L")
        assert order.index("BASE") < order.index("R")
        assert order.index("L") < order.index("TOP")
        assert order.index("R") < order.index("TOP")


class TestRunPayroll:
    def test_no_double_count_of_summary_item(self):
        """汇总项必须标 statistical，否则 gross 重复累加子项。

        服务器实测发现：20000+60 得 GROSS=20060，
        若 GROSS 也是 income，gross 变成 20120（OT 被算两次）。
        """
        items = [
            item("OT", "ROUND(actual_minutes, 0)", calc_order=10, item_type="income"),
            item("BASE", "base_salary", calc_order=20, item_type="income"),
            item("GROSS", "BASE + OT", calc_order=50, item_type="statistical"),
            item("SI", "si_employee", calc_order=60, item_type="deduction"),
        ]
        s = run_payroll(items, FIELDS, tax=D("500"))
        assert s.gross_pay == D("20060")
        assert s.net_pay == D("17810")

    def test_summary_item_not_counted(self):
        items = [
            item("BASE", "base_salary", item_type="income"),
            item("GROSS", "BASE", item_type="statistical"),
        ]
        s = run_payroll(items, {"base_salary": D("20000")})
        by_code = {r.code: r for r in s.items}
        assert by_code["GROSS"].counted is False
        assert by_code["BASE"].counted is True

    def test_summary_item_value_still_shown(self):
        """汇总项不计入合计，但金额仍要展示给 HR 看。"""
        items = [
            item("BASE", "base_salary", item_type="income"),
            item("GROSS", "BASE * 1.1", item_type="statistical"),
        ]
        s = run_payroll(items, {"base_salary": D("10000")})
        by_code = {r.code: r for r in s.items}
        assert by_code["GROSS"].amount == D("11000.00")
        assert s.gross_pay == D("10000.00")

    def test_deduction_reduces_net(self):
        items = [
            item("BASE", "base_salary", item_type="income"),
            item("SI", "si_employee", item_type="deduction"),
        ]
        s = run_payroll(items, FIELDS)
        assert s.net_pay == s.gross_pay - s.deduction

    def test_tax_subtracted(self):
        items = [item("BASE", "base_salary", item_type="income")]
        s = run_payroll(items, {"base_salary": D("10000")}, tax=D("500"))
        assert s.net_pay == D("9500.00")

    def test_no_tax_defaults_zero(self):
        items = [item("BASE", "base_salary", item_type="income")]
        s = run_payroll(items, {"base_salary": D("10000")})
        assert s.tax == D("0")
        assert s.net_pay == D("10000.00")

    def test_order_independent_result(self):
        """同样的项无论传入顺序如何，结果必须一致。"""
        a = [
            item("B", "base_salary", calc_order=20, item_type="income"),
            item("A", "base_salary / 2", calc_order=10, item_type="income"),
        ]
        b = list(reversed(a))
        assert run_payroll(a, {"base_salary": D("20000")}).gross_pay == \
            run_payroll(b, {"base_salary": D("20000")}).gross_pay

    def test_chain_resolves_correctly(self):
        """链式依赖按拓扑序求值，每步都能拿到前项结果。

        GROSS/NET/TOTAL 都是汇总项 → statistical（不计入合计）。
        """
        items = [
            item("TOTAL", "NET + 1", calc_order=40, item_type="statistical"),
            item("NET", "GROSS - SI", calc_order=30, item_type="statistical"),
            item("GROSS", "base_salary", calc_order=10, item_type="income"),
            item("SI", "si_employee", calc_order=20, item_type="deduction"),
        ]
        s = run_payroll(items, FIELDS)
        by_code = {r.code: r.amount for r in s.items}
        assert by_code["GROSS"] == D("20000")
        assert by_code["NET"] == D("18250")
        assert by_code["TOTAL"] == D("18251")

    def test_results_carry_formula(self):
        """结果要能回答"这个数怎么算出来的"。"""
        s = run_payroll([item("BASE", "base_salary", item_type="income")],
                        {"base_salary": D("10000")})
        assert s.items[0].formula == "base_salary"
        assert s.items[0].name == "BASE"

    def test_to_dict_serializable(self):
        s = run_payroll([item("BASE", "base_salary", item_type="income")],
                        {"base_salary": D("10000")}, tax=D("100"))
        d = s.to_dict()
        assert d["net_pay"] == "9900.00"
        assert isinstance(d["items"], list)


class TestFailSafeGuards:
    """这些守卫存在的意义：不让错误配置算出错误工资。"""

    def test_negative_rejected(self):
        with pytest.raises(PayrollRuleError) as e:
            run_payroll([item("X", "-100", item_type="income")], {})
        assert "负数" in str(e.value)

    def test_negative_allowed_when_flagged(self):
        """冲回/调整项需要允许负数。"""
        s = run_payroll(
            [item("ADJ", "-500", item_type="income", allow_negative=True)], {}
        )
        assert s.items[0].amount == D("-500.00")

    def test_absurd_amount_rejected(self):
        with pytest.raises(PayrollRuleError) as e:
            run_payroll([item("X", str(MAX_SALARY_AMOUNT + 1), item_type="income")], {})
        assert "合理区间" in str(e.value)

    def test_amount_at_limit_allowed(self):
        s = run_payroll([item("X", str(MAX_SALARY_AMOUNT - 1), item_type="income")], {})
        assert s.gross_pay == MAX_SALARY_AMOUNT - 1

    def test_missing_variable_fails_closed(self):
        """字段未赋值时**报错**而非当 0。

        表达式引擎对未定义变量是 fail-closed 的：若当 0 处理，
        HR 拼错变量名会让整项静默算成 0 而无人察觉。
        调用方必须显式传 0（如某人本月无加班）来表达"就是 0"。
        """
        with pytest.raises(PayrollRuleError) as e:
            run_payroll(
                [item("X", "actual_minutes", item_type="income")],
                {"base_salary": D("10000")},
            )
        assert "无法计算" in str(e.value) and "当期数据" in str(e.value)

    def test_explicit_zero_works(self):
        """显式传 0 表示"本月无加班"是可以的。"""
        s = run_payroll(
            [item("X", "actual_minutes", item_type="income")],
            {"actual_minutes": D("0")},
        )
        assert s.items[0].amount == D("0.00")

    def test_syntax_error_rejected(self):
        with pytest.raises(PayrollRuleError) as e:
            validate_graph([item("X", "base_salary +")])
        assert "薪资项「X」" in str(e.value) and "公式写法有误" in str(e.value) and "运算符" in str(e.value)

    def test_empty_code_rejected(self):
        with pytest.raises(PayrollRuleError):
            validate_graph([item("", "1")])

    def test_forbidden_function_rejected(self):
        """白名单外的函数必须拒绝——安全底线。"""
        with pytest.raises(PayrollRuleError):
            validate_graph([item("X", "__import__('os')")])


@pytest.mark.parametrize("formula", [
    "base_salary / 0", "base_salary / (2 - 2)", "ROUND(base_salary / ABS(-0), 2)",
    "base_salary / COALESCE(0, 1)", "base_salary / ROUND(0.001, 2)",
    "base_salary / (1 / (4 - 4))", "base_salary / IF(1, 0, 2)",
])
def test_known_zero_divisor_rejected_before_publication(formula):
    row = item("BASE", formula, name="基本工资")
    for check in (lambda: validate_fields(row), lambda: validate_graph([row])):
        with pytest.raises(PayrollRuleError, match="基本工资.*除数不能为 0"):
            check()


@pytest.mark.parametrize("formula", ["ABS()", "MIN()", "ROUND(1)", "base_salary +", "MAX(1, )"])
def test_invalid_formula_explained_by_name(formula):
    with pytest.raises(PayrollRuleError, match="全勤奖金"):
        validate_fields(item("BONUS", formula, name="全勤奖金"))


def test_dynamic_denominator_uses_real_values_and_preserves_valid_fallbacks():
    rows = [item("AVERAGE", "base_salary / actual_minutes")]
    validate_graph(rows)
    assert run_payroll(rows, {"base_salary": D(100), "actual_minutes": D(4)}).gross_pay == D(25)
    with pytest.raises(PayrollRuleError, match="当期数据"):
        run_payroll(rows, {"base_salary": D(100), "actual_minutes": D(0)})
    for formula in ("COALESCE(1 / 0, 1)", "1 or (1 / 0)", "1 / COALESCE(1 / 0, 1)"):
        assert run_payroll([item("ONE", formula)], {}).gross_pay == D(1)


@pytest.mark.parametrize('formula', [
    'base_salary / COALESCE(ABS(0,1),1)', 'COALESCE(base_salary, ABS())',
    '1 or MAX()', 'COALESCE(1, ROUND(1))', 'COALESCE(1 / 0, IF(1,2))',
])
def test_all_formula_branches_require_well_formed_function_arguments(formula):
    with pytest.raises(PayrollRuleError, match='括号'):
        validate_graph([item('BASE', formula)])


def test_no_valid_wage_value_must_not_silently_turn_into_zero_pay():
    failed_fallback = [item('BASE', 'COALESCE(base_salary / actual_minutes, 1 / 0)')]
    fields = {'base_salary': D(120), 'actual_minutes': D(0)}
    with pytest.raises(PayrollRuleError, match='没有可用的计算结果'):
        run_payroll(failed_fallback, fields)
    assert run_payroll(failed_fallback, {**fields, 'actual_minutes': D(2)}).gross_pay == D(60)
    assert run_payroll([item('BASE', 'COALESCE(base_salary / actual_minutes, 0)')], fields).gross_pay == 0
