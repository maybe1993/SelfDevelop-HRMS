"""受限表达式求值器（禁 eval/exec）。

服务于两处：
1. 审批流条件分支（approval_engine §4）
2. 薪资公式（payroll_engine §4）

安全底线（ADR-001 §4）：
- **绝不**把管理员输入的字符串交给 eval/exec/compile
- 白名单 AST 节点；只遍历解析树
- 失败一律 fail-closed（条件求值失败 → 视为不成立）
- 步数/深度/长度上限，防资源耗尽

语法（刻意保持最小集，不做通用编程语言）：
    数字、字符串、+ - * /、比较 > >= < <= == !=、逻辑 and or not、
    括号、变量引用（name）、函数白名单
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, DivisionByZero, InvalidOperation

MAX_LENGTH = 2000
MAX_DEPTH = 20
MAX_STEPS = 100_000

# 允许引用的变量名（由调用方校验）
ALLOWED_FUNCTIONS = frozenset({"MIN", "MAX", "ABS", "ROUND", "COALESCE", "IF", "CLAMP"})


class ExpressionError(Exception):
    """表达式非法或求值失败。"""


# ---------------- 词法 ----------------
class Token:
    __slots__ = ("kind", "value")

    def __init__(self, kind: str, value) -> None:
        self.kind = kind
        self.value = value

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"Token({self.kind},{self.value!r})"


def tokenize(src: str) -> list[Token]:
    if len(src) > MAX_LENGTH:
        raise ExpressionError(f"表达式过长（>{MAX_LENGTH} 字符）")
    tokens: list[Token] = []
    i = 0
    n = len(src)
    while i < n:
        c = src[i]
        if c.isspace():
            i += 1
            continue
        if c.isdigit() or (c == "." and i + 1 < n and src[i + 1].isdigit()):
            j = i
            while j < n and (src[j].isdigit() or src[j] == "."):
                j += 1
            text = src[i:j]
            if text.count(".") > 1:
                raise ExpressionError(f"数字格式非法：{text}")
            tokens.append(Token("number", Decimal(text)))
            i = j
            continue
        if c.isalpha() or c == "_":
            j = i
            while j < n and (src[j].isalnum() or src[j] == "_"):
                j += 1
            tokens.append(Token("name", src[i:j]))
            i = j
            continue
        if c in "<>=!":
            if i + 1 < n and src[i + 1] == "=":
                tokens.append(Token("op", src[i : i + 2]))
                i += 2
            else:
                tokens.append(Token("op", c))
                i += 1
            continue
        if c in "+-*/()":
            tokens.append(Token("op", c))
            i += 1
            continue
        if c == ",":
            tokens.append(Token("op", ","))
            i += 1
            continue
        raise ExpressionError(f"不允许的字符：{c!r}")
    return tokens


# ---------------- 语法（Pratt / 优先级爬升）----------------
# 比较运算的最低优先级：3（与 _BINARY_PRECEDENCE 中比较项一致）
_COMPARISON_PREC = 3

_BINARY_PRECEDENCE = {
    "or": 1,
    "and": 2,
    "==": 3, "!=": 3, "<": 3, "<=": 3, ">": 3, ">=": 3,
    "+": 4, "-": 4,
    "*": 5, "/": 5,
}


@dataclass
class Parser:
    tokens: list[Token]
    pos: int = 0

    def peek(self) -> Token | None:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def next(self) -> Token:
        tok = self.peek()
        if tok is None:
            raise ExpressionError("表达式意外结束")
        self.pos += 1
        return tok

    def expect_op(self, op: str) -> None:
        tok = self.next()
        if tok.kind != "op" or tok.value != op:
            raise ExpressionError(f"期望 {op}，实际得到 {tok.value!r}")

    def parse(self, depth: int = 0) -> tuple:
        if depth > MAX_DEPTH:
            raise ExpressionError(f"表达式嵌套过深（>{MAX_DEPTH}）")
        node = self.parse_primary(depth)
        while True:
            tok = self.peek()
            if tok is None:
                return node
            # and/or 以字面量出现。
            # 右操作数用同优先级 + 1（而非 prec-1），
            # 否则比较运算（优先级更高）会先在左侧被吞掉，
            # 导致 "1 > 2 or 2 < 4" 之类表达式算错（服务器实测发现）。
            if tok.kind == "name" and tok.value in ("and", "or"):
                self.next()
                right = self.parse_binary(self._prec(tok.value) + 1, depth + 1)
                node = ("logic", tok.value, node, right)
                continue
            if tok.kind == "op" and tok.value in _BINARY_PRECEDENCE:
                prec = self._prec(tok.value)
                self.next()
                right = self.parse_binary(prec, depth + 1)
                node = ("binary", tok.value, node, right)
                continue
            return node

    @staticmethod
    def _prec(op: str) -> int:
        return _BINARY_PRECEDENCE[op]

    def parse_binary(self, min_prec: int, depth: int) -> tuple:
        left = self.parse_primary(depth)
        while True:
            tok = self.peek()
            if tok is None:
                return left
            op = None
            if tok.kind == "op" and tok.value in _BINARY_PRECEDENCE:
                op = tok.value
            elif tok.kind == "name" and tok.value in ("and", "or"):
                op = tok.value
            if op is None or self._prec(op) < min_prec:
                return left
            self.next()
            right = self.parse_binary(self._prec(op) + 1, depth + 1)
            left = ("logic", op, left, right) if op in ("and", "or") else ("binary", op, left, right)

    def parse_primary(self, depth: int) -> tuple:
        tok = self.next()
        if tok.kind == "number":
            return ("num", tok.value)
        if tok.kind == "op" and tok.value == "-":
            return ("neg", self.parse_primary(depth + 1))
        if tok.kind == "op" and tok.value == "(":
            node = self.parse(depth + 1)
            self.expect_op(")")
            return node
        if tok.kind == "name":
            name = tok.value
            if name == "not":
                # not 的操作数应是完整的比较表达式（not 1 > 2 == not (1 > 2)），
                # 不能只取一个 primary，否则 "not 1 > 2" 会被解析成 "(not 1) > 2"。
                return ("logic", "not", self.parse_binary(_COMPARISON_PREC, depth + 1), None)
            nxt = self.peek()
            if nxt and nxt.kind == "op" and nxt.value == "(":
                if name not in ALLOWED_FUNCTIONS:
                    raise ExpressionError(f"函数不在白名单内：{name}")
                self.next()
                args = []
                if not (self.peek() and self.peek().kind == "op" and self.peek().value == ")"):
                    args.append(self.parse(depth + 1))
                    while True:
                        nxt2 = self.peek()
                        if nxt2 and nxt2.kind == "op" and nxt2.value == ",":
                            self.next()
                            args.append(self.parse(depth + 1))
                        else:
                            break
                self.expect_op(")")
                return ("call", name, args)
            return ("var", name)
        raise ExpressionError(f"无法解析的记号：{tok.value!r}")


def parse(src: str) -> tuple:
    tokens = tokenize(src)
    if not tokens:
        raise ExpressionError("表达式为空")
    p = Parser(tokens)
    node = p.parse()
    if p.peek() is not None:
        raise ExpressionError(f"表达式尾部有多余内容：{p.peek().value!r}")
    return node


# ---------------- 求值 ----------------
def _to_bool(v) -> bool:
    if isinstance(v, bool):
        return v
    if isinstance(v, Decimal):
        return v != 0
    raise ExpressionError(f"无法作为布尔值：{v!r}")


def evaluate(node: tuple, variables: dict, steps: list[int] | None = None) -> object:
    """对 AST 求值。变量必须在 variables 中，否则报错（fail-closed）。"""
    steps = steps if steps is not None else [0]
    steps[0] += 1
    if steps[0] > MAX_STEPS:
        raise ExpressionError("求值步数超限（疑似死循环）")

    kind = node[0]
    if kind == "num":
        return node[1]
    if kind == "var":
        name = node[1]
        if name not in variables:
            raise ExpressionError(f"变量未定义或不在白名单内：{name}")
        return variables[name]
    if kind == "neg":
        val = evaluate(node[1], variables, steps)
        return -to_decimal(val)
    if kind == "logic":
        op = node[1]
        if op == "not":
            return not _to_bool(evaluate(node[2], variables, steps))
        left = _to_bool(evaluate(node[2], variables, steps))
        if op == "and":
            # 短路：左假直接返回，无需计算右侧（右侧可能抛异常）
            if not left:
                return False
            return _to_bool(evaluate(node[3], variables, steps))
        if op == "or":
            # 短路：左真直接返回
            if left:
                return True
            return _to_bool(evaluate(node[3], variables, steps))
        raise ExpressionError(f"未知逻辑运算符：{op}")
    if kind == "binary":
        op = node[1]
        left = evaluate(node[2], variables, steps)
        right = evaluate(node[3], variables, steps)
        return _binary(op, left, right)
    if kind == "call":
        name = node[1]
        args = [evaluate(a, variables, steps) for a in node[2]]
        return _call(name, args)
    raise ExpressionError(f"未知节点类型：{kind}")


def to_decimal(v) -> Decimal:
    if isinstance(v, Decimal):
        return v
    if isinstance(v, bool):
        return Decimal(1) if v else Decimal(0)
    if isinstance(v, int):
        return Decimal(v)
    if isinstance(v, str):
        try:
            return Decimal(v)
        except InvalidOperation as exc:
            raise ExpressionError(f"字符串无法转数字：{v!r}") from exc
    raise ExpressionError(f"类型不支持：{type(v).__name__}")


def _binary(op: str, left, right):
    if op in ("==", "!="):
        eq = left == right
        return eq if op == "==" else not eq
    a, b = to_decimal(left), to_decimal(right)
    if op == "+":
        return a + b
    if op == "-":
        return a - b
    if op == "*":
        return a * b
    if op == "/":
        if b == 0:
            # 除零必须报错：静默返回 0 会算错工资
            raise ExpressionError("除数不能为 0")
        return a / b
    if op == ">":
        return a > b
    if op == ">=":
        return a >= b
    if op == "<":
        return a < b
    if op == "<=":
        return a <= b
    raise ExpressionError(f"不支持的运算符：{op}")


def _call(name: str, args: list):
    if name == "IF":
        if len(args) != 3:
            raise ExpressionError("IF 需要 3 个参数")
        return args[1] if _to_bool(args[0]) else args[2]
    if name == "COALESCE":
        for a in args:
            if a is not None:
                return a
        return None
    if name == "MIN":
        return min((to_decimal(a) for a in args))
    if name == "MAX":
        return max((to_decimal(a) for a in args))
    if name == "ABS":
        return abs(to_decimal(args[0]))
    if name == "ROUND":
        if len(args) != 2:
            raise ExpressionError("ROUND 需要 2 个参数")
        digits = int(to_decimal(args[1]))
        return to_decimal(args[0]).quantize(Decimal(1).scaleb(-digits))
    if name == "CLAMP":
        if len(args) != 3:
            raise ExpressionError("CLAMP 需要 3 个参数")
        v, lo, hi = to_decimal(args[0]), to_decimal(args[1]), to_decimal(args[2])
        if lo > hi:
            raise ExpressionError("CLAMP 的下限不能大于上限")
        return max(lo, min(hi, v))
    raise ExpressionError(f"函数未实现：{name}")


def evaluate_expression(src: str, variables: dict) -> object:
    """解析并求值一步到位。"""
    return evaluate(parse(src), variables)


def evaluate_condition(src: str, variables: dict) -> bool:
    """求值条件表达式。

    fail-closed：任何异常都视为"条件不成立"（False），
    绝不因表达式出错而意外放行审批。
    """
    try:
        return _to_bool(evaluate_expression(src, variables))
    except ExpressionError:
        return False