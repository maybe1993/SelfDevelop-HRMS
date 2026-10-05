"""算薪任务状态机与锁定/调整规则。

对应 docs/design/payroll-engine.md §8。

核心不变量（P3 锁定后只增不改）：
- 锁定前可以反复试算，草稿可被覆盖
- **锁定后不可覆盖任何金额**；修正只能追加调整单
- 重开 = 作废并重建，不是"解锁后随便改"（否则历史工资失去可信度）
- 个税台账只在锁定时累加，重复锁定必须幂等跳过

把规则做成纯函数而非散落在 API 里，是为了能穷举所有非法路径测试。
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

# 任务状态
TASK_DRAFT = "draft"
TASK_CALCULATED = "calculated"
TASK_LOCKED = "locked"
TASK_VOID = "void"

# 工资单状态
DETAIL_DRAFT = "draft"
DETAIL_LOCKED = "locked"
DETAIL_ADJUSTED = "adjusted"

# 调整单类型
ADJ_SUPPLEMENT = "supplement"
ADJ_REVERSAL = "reversal"
ADJ_CORRECTION = "correction"


class PayrollStateError(Exception):
    """非法状态迁移（fail-closed）。

    与 PayrollRuleError 分开：前者是"配置错了"，
    这里是"流程不能这么走"，HR 需要看到不同提示。

    显式提供 .message：API 层用它构造 404 响应，
    若只有 str(e) 就要在每个 except 块里重复转换。
    """

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


# 任务状态迁移表
TASK_TRANSITIONS: dict[str, frozenset[str]] = {
    TASK_DRAFT: frozenset({TASK_CALCULATED, TASK_VOID}),
    # 试算完成 → 可再次试算（覆盖草稿）或锁定
    TASK_CALCULATED: frozenset({TASK_CALCULATED, TASK_LOCKED, TASK_VOID}),
    # **已锁定没有任何出边**——只能作废整个任务重新来
    TASK_LOCKED: frozenset({TASK_VOID}),
    # 已作废是终态
    TASK_VOID: frozenset(),
}


def can_transition_task(src: str, dst: str) -> bool:
    return dst in TASK_TRANSITIONS.get(src, frozenset())


def assert_task_transition(src: str, dst: str) -> None:
    if not can_transition_task(src, dst):
        raise PayrollStateError(task_transition_error(src, dst))


def task_transition_error(src: str, dst: str) -> str:
    """可读的迁移失败原因。

    特别注意锁定态：要说清"不能改，要修正请走调整单"，
    而不是笼统地说"非法操作"。
    """
    labels = {
        TASK_DRAFT: "草稿",
        TASK_CALCULATED: "试算完成",
        TASK_LOCKED: "已锁定",
        TASK_VOID: "已作废",
    }
    from_label = labels.get(src, src)
    to_label = labels.get(dst, dst)

    if src == TASK_LOCKED and dst == TASK_CALCULATED:
        return (
            f"工资已锁定，不能重新试算覆盖。锁定后的金额不会被修改；"
            f"如需修正请使用「调整单」追加补发或冲回。"
        )
    if src == TASK_VOID:
        return f"任务已作废（终态），不能再变为「{to_label}」。请新建算薪任务。"
    if src == TASK_DRAFT and dst == TASK_LOCKED:
        return "任务尚未试算完成，不能直接锁定。请先执行试算。"
    return f"任务当前为「{from_label}」，不能变更为「{to_label}」。"


def assert_can_lock(task_status: str, detail_count: int) -> None:
    """锁定前置校验。

    空任务锁定没有意义，且会让人以为"这个月算过了"。
    """
    if task_status != TASK_CALCULATED:
        raise PayrollStateError(task_transition_error(task_status, TASK_LOCKED))
    if detail_count == 0:
        raise PayrollStateError(
            "当前任务没有任何工资单，不能锁定。请先执行试算并确认已生成工资单。"
        )


def assert_can_adjust(detail_status: str) -> None:
    """调整单前置校验：只有已锁定的工资单才能追加调整。

    草稿态直接改金额即可，不需要调整单——
    否则会出现"草稿 + 调整单"这种自相矛盾的状态。
    """
    if detail_status == DETAIL_DRAFT:
        raise PayrollStateError(
            "该工资单尚未锁定，请直接重新试算修改，无需创建调整单。"
        )
    if detail_status not in (DETAIL_LOCKED, DETAIL_ADJUSTED):
        raise PayrollStateError(f"工资单状态「{detail_status}」不允许创建调整单。")


def idempotency_key(scheme_id: int, period: str, rule_version: str) -> str:
    """幂等键（P4）。

    同一方案 + 期间 + 规则版本只应有一个任务。
    重复触发算薪时靠这个键返回既有任务，而不是新建一个——
    否则个税台账会被重复累加，员工被多扣税。
    """
    return f"scheme={scheme_id}:period={period}:rule={rule_version}"


def net_after_adjustments(base_net: Decimal, adjustments: list[Decimal]) -> Decimal:
    """最终净额 = 原单金额 + 各调整单金额。

    冲回为负数、补发为正数，天然相加即可。
    """
    total = Decimal(base_net)
    for adj in adjustments:
        total += Decimal(str(adj))
    return total.quantize(Decimal("0.01"))


def validate_adjustment(
    *, adjust_type: str, amount: Decimal, reason: str | None, detail_status: str
) -> None:
    """调整单内容校验。"""
    assert_can_adjust(detail_status)

    if adjust_type not in (ADJ_SUPPLEMENT, ADJ_REVERSAL, ADJ_CORRECTION):
        raise PayrollStateError(f"未知的调整类型「{adjust_type}」。")
    if not reason or not reason.strip():
        # 调整单没有理由 = 无法审计，必须拒绝
        raise PayrollStateError("调整单必须填写原因，锁定后的每一笔变更都要可追溯。")
    if amount == 0:
        raise PayrollStateError("调整金额不能为 0。如确需冲回请选择「冲回」类型。")
