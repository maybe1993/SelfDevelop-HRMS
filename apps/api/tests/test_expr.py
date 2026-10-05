"""受限表达式求值器测试。

重点验证**安全性**（不能绕过白名单）与**fail-closed** 行为。
"""
from decimal import Decimal

import pytest

from app.services.expr import (
    MAX_LENGTH,
    ExpressionError,
    evaluate_condition,
    evaluate_expression,
    parse,
)


class TestArithmetic:
    def test_addition(self):
        assert evaluate_expression("1 + 2", {}) == Decimal(3)

    def test_precedence(self):
        assert evaluate_expression("2 + 3 * 4", {}) == Decimal(14)

    def test_parentheses(self):
        assert evaluate_expression("(2 + 3) * 4", {}) == Decimal(20)

    def test_decimal_division(self):
        assert evaluate_expression("10 / 4", {}) == Decimal("2.5")

    def test_negative_number(self):
        assert evaluate_expression("-5 + 3", {}) == Decimal(-2)

    def test_division_by_zero_raises(self):
        """除零必须报错——静默返回 0 会算错工资。"""
        with pytest.raises(ExpressionError):
            evaluate_expression("10 / 0", {})

    def test_decimal_precision_preserved(self):
        assert evaluate_expression("0.1 + 0.2", {}) == Decimal("0.3")


class TestComparisonAndLogic:
    def test_greater_than(self):
        assert evaluate_expression("5 > 3", {}) is True

    def test_equal(self):
        assert evaluate_expression("5 == 5", {}) is True

    def test_not_equal(self):
        assert evaluate_expression("5 != 4", {}) is True

    def test_and(self):
        assert evaluate_expression("5 > 3 and 2 < 4", {}) is True

    def test_or(self):
        assert evaluate_expression("1 > 2 or 2 < 4", {}) is True

    def test_not(self):
        assert evaluate_expression("not 1 > 2", {}) is True

    def test_chained_logic(self):
        assert evaluate_expression("(5 > 3 and 2 < 4) or false", {}) is True


class TestVariables:
    def test_variable_substitution(self):
        assert evaluate_expression("leave_days > 3", {"leave_days": Decimal(5)}) is True

    def test_variable_below_threshold(self):
        assert evaluate_expression("leave_days > 3", {"leave_days": Decimal(1)}) is False

    def test_undefined_variable_raises(self):
        """未定义变量必须报错，不能默认为 0。"""
        with pytest.raises(ExpressionError):
            evaluate_expression("unknown_var > 1", {"other": Decimal(1)})


class TestFunctionWhitelist:
    def test_min(self):
        assert evaluate_expression("MIN(3, 1, 2)", {}) == Decimal(1)

    def test_max(self):
        assert evaluate_expression("MAX(3, 1, 2)", {}) == Decimal(3)

    def test_abs(self):
        assert evaluate_expression("ABS(0 - 5)", {}) == Decimal(5)

    def test_round(self):
        assert evaluate_expression("ROUND(3.14159, 2)", {}) == Decimal("3.14")

    def test_coalesce(self):
        assert evaluate_expression("COALESCE(base_salary, 0)", {}) == Decimal(0)

    def test_if_function(self):
        assert evaluate_expression("IF(1 > 0, 100, 200)", {}) == Decimal(100)

    def test_clamp(self):
        """CLAMP 用于社保基数上下限。"""
        assert evaluate_expression("CLAMP(999999, 4492, 19827)", {}) == Decimal(19827)

    def test_clamp_below_floor(self):
        assert evaluate_expression("CLAMP(100, 4492, 19827)", {}) == Decimal(4492)

    def test_clamp_reversed_bounds_raises(self):
        with pytest.raises(ExpressionError):
            evaluate_expression("CLAMP(1, 100, 50)", {})


class TestSecurityBoundary:
    """这些是本模块存在的核心原因。"""

    def test_python_builtin_call_rejected(self):
        for evil in ("__import__('os')", "eval('1')", "exec('x')"):
            with pytest.raises(ExpressionError):
                evaluate_expression(evil, {})

    def test_attribute_access_rejected(self):
        with pytest.raises(ExpressionError):
            evaluate_expression("salary.__class__", {"salary": Decimal(1)})

    def test_unknown_function_rejected(self):
        with pytest.raises(ExpressionError):
            evaluate_expression("SYSTEM('rm -rf /')", {})

    def test_illegal_character_rejected(self):
        for evil in ("1;2", "a['b']", "1 + `x`"):
            with pytest.raises(ExpressionError):
                evaluate_expression(evil, {})

    def test_oversized_expression_rejected(self):
        with pytest.raises(ExpressionError):
            evaluate_expression("1 + " * (MAX_LENGTH // 2) + "1", {})

    def test_deep_nesting_rejected(self):
        with pytest.raises(ExpressionError):
            evaluate_expression("(" * 40 + "1" + ")" * 40, {})

    def test_empty_expression_rejected(self):
        with pytest.raises(ExpressionError):
            evaluate_expression("", {})

    def test_trailing_garbage_rejected(self):
        with pytest.raises(ExpressionError):
            evaluate_expression("1 + 1 2", {})


class TestFailClosedConditions:
    """条件求值失败必须视为 False，绝不因异常而放行审批。"""

    @pytest.mark.parametrize(
        "expr",
        [
            "undefined_var > 1",   # 变量未定义
            "1 / 0 > 1",          # 除零
            "BADFUNC(1)",         # 非白名单函数
            "1 +",                # 语法错误
        ],
    )
    def test_condition_failures_are_false(self, expr):
        assert evaluate_condition(expr, {}) is False

    def test_valid_condition_true(self):
        assert evaluate_condition("days > 3", {"days": Decimal(5)}) is True

    def test_valid_condition_false(self):
        assert evaluate_condition("days > 3", {"days": Decimal(1)}) is False


class TestPayrollRealFormulas:
    """贴近真实薪资公式，确保表达式引擎够用。"""

    def test_overtime_pay_formula(self):
        result = evaluate_expression(
            "ROUND(ot_hours * hourly_rate * multiplier, 2)",
            {"ot_hours": Decimal(8), "hourly_rate": Decimal(125), "multiplier": Decimal("1.5")},
        )
        assert result == Decimal("1500.00")

    def test_hourly_rate_formula(self):
        result = evaluate_expression(
            "ROUND(base_salary / workdays / daily_hours, 2)",
            {"base_salary": Decimal(21710), "workdays": Decimal("21.71"),
             "daily_hours": Decimal(8)},
        )
        assert result == Decimal("125.00")

    def test_si_base_clamp(self):
        result = evaluate_expression(
            "CLAMP(declared_base, si_min, si_max)",
            {"declared_base": Decimal(50000), "si_min": Decimal(4492), "si_max": Decimal(19827)},
        )
        assert result == Decimal(19827)

    def test_tiered_tax_bracket(self):
        """累计预扣个税的区间判断。"""
        result = evaluate_expression(
            "IF(cumulative_taxable <= 3000, cumulative_taxable * 0.03,"
            " IF(cumulative_taxable <= 12000, cumulative_taxable * 0.1 - 210,"
            " IF(cumulative_taxable <= 25000, cumulative_taxable * 0.2 - 1410, 0)))",
            {"cumulative_taxable": Decimal(10000)},
        )
        assert result == Decimal("790.00")


class TestParseOnly:
    def test_parse_returns_ast(self):
        node = parse("1 + 1")
        assert node[0] in ("binary", "logic", "num")

    def test_parse_rejects_invalid(self):
        with pytest.raises(ExpressionError):
            parse("1 +")