"""人事生命周期规则（纯逻辑）。

对应 W3：入职/转正/调动/离职/合同到期。

这些规则决定员工档案的**状态合法性**。写错会导致：
- 员工状态与实际用工不符 → 社保、算薪全错
- 离职后仍能算薪，或在职员工被算成离职
- 合同到期未预警 → 违法风险

因此所有非法迁移都**显式拒绝**并给出可读原因，而不是静默放行。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

# 员工状态
STATUS_PROBATION = "probation"   # 试用期
STATUS_ACTIVE = "active"         # 在职
STATUS_LEFT = "left"             # 离职

VALID_STATUSES = frozenset({STATUS_PROBATION, STATUS_ACTIVE, STATUS_LEFT})

# 生命周期事件
EVENT_HIRE = "hire"              # 入职
EVENT_CONFIRM = "confirm"        # 转正
EVENT_TRANSFER = "transfer"      # 调动
EVENT_REHIRE = "rehire"          # 返聘
EVENT_RESIGN = "resign"          # 离职

# 合同状态
CONTRACT_ACTIVE = "active"
CONTRACT_EXPIRING = "expiring"
CONTRACT_EXPIRED = "expired"
CONTRACT_TERMINATED = "terminated"


@dataclass(frozen=True)
class Transition:
    """一次状态迁移。"""

    src: str
    action: str
    dst: str

    def key(self) -> tuple[str, str]:
        return (self.src, self.action)


# 允许的迁移表。**白名单制**：表里没有的一律拒绝。
ALLOWED_TRANSITIONS: frozenset[Transition] = frozenset(
    {
        Transition("", EVENT_HIRE, STATUS_PROBATION),
        # 试用期 → 在职（转正）
        Transition(STATUS_PROBATION, EVENT_CONFIRM, STATUS_ACTIVE),
        # 在职 → 离职
        Transition(STATUS_ACTIVE, EVENT_RESIGN, STATUS_LEFT),
        # 试用期未转正即离职（试用期内辞退）
        Transition(STATUS_PROBATION, EVENT_RESIGN, STATUS_LEFT),
        # 离职 → 返聘（重新入职）
        Transition(STATUS_LEFT, EVENT_REHIRE, STATUS_PROBATION),
    }
)

# 调动不改变在职状态（换部门/岗位），但需要记录
STATUS_PRESERVING_ACTIONS = frozenset({EVENT_TRANSFER})


class InvalidTransition(Exception):
    """非法状态迁移。"""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def can_transition(src: str, action: str) -> bool:
    """该状态下能否执行该动作。

    调动等「不改变状态」的动作在 ALLOWED_TRANSITIONS 里没有条目，
    但它们合法——判定口径必须与 apply_event 一致，否则两处互相矛盾。
    """
    if action in STATUS_PRESERVING_ACTIONS:
        # 保状态动作只在**在职**状态下合法：离职员工不能被调动，
        # 否则会静默修改一个已经离职的人的档案。
        return src in (STATUS_PROBATION, STATUS_ACTIVE)
    return any(t.src == src and t.action == action for t in ALLOWED_TRANSITIONS)


def next_status(src: str, action: str) -> str:
    """返回迁移后的状态；非法迁移抛 InvalidTransition（fail-closed）。

    先查迁移表再校验状态：迁移表是白名单的**唯一事实来源**，
    表中存在 ("", hire) 就说明空状态（尚未入职）是合法起点。
    """
    for t in ALLOWED_TRANSITIONS:
        if t.src == src and t.action == action:
            return t.dst
    if src not in VALID_STATUSES:
        raise InvalidTransition(f"未知状态「{src}」，无法执行「{action_label(action)}」")
    raise InvalidTransition(
        f"当前状态「{status_label(src)}」下不能执行「{action_label(action)}」"
    )


def apply_event(employee, action: str, *, effective_date: date, **fields) -> None:
    """对员工对象应用生命周期事件（纯内存操作，不落库）。

    校验顺序刻意如此：**先校验后赋值**，避免非法操作留下半成品状态。
    """
    src = employee.status

    if action in STATUS_PRESERVING_ACTIONS:
        if employee.status not in (STATUS_PROBATION, STATUS_ACTIVE):
            raise InvalidTransition(
                f"当前状态「{status_label(employee.status)}」下不能执行"
                f"「{action_label(action)}」"
            )
        # 调动不改状态，但要记录变更
        for k, v in fields.items():
            if v is not None:
                setattr(employee, k, v)
        return

    dst = next_status(src, action)

    if action == EVENT_HIRE:
        employee.hire_date = effective_date
        employee.status = dst
        return

    if action == EVENT_CONFIRM:
        employee.status = dst
        return

    if action == EVENT_RESIGN:
        employee.status = dst
        employee.leave_date = effective_date
        return

    if action == EVENT_REHIRE:
        employee.status = dst
        employee.hire_date = effective_date
        employee.leave_date = None
        employee.last_pay_date = None
        return

    employee.status = dst


def status_label(status: str) -> str:
    return {
        STATUS_PROBATION: "试用期",
        STATUS_ACTIVE: "在职",
        STATUS_LEFT: "离职",
    }.get(status, status)


def action_label(action: str) -> str:
    return {
        EVENT_HIRE: "入职",
        EVENT_CONFIRM: "转正",
        EVENT_TRANSFER: "调动",
        EVENT_REHIRE: "返聘",
        EVENT_RESIGN: "离职",
    }.get(action, action)


# ---------- 试用期与合同 ----------
def probation_due(hire_date: date, months: int = 3) -> date:
    """转正到期日。months<=0 表示无固定试用期。"""
    if months <= 0:
        raise ValueError("试用期月数必须大于 0")
    return hire_date + timedelta(days=months * 30)


def contract_status(
    *, start_date: date, end_date: date | None, today: date, warn_days: int = 30,
    terminated: bool = False,
) -> str:
    """合同状态判定。

    到期预警是 Gate 门槛（"合同到期预警定时任务实测触发"），
    判定必须与定时任务使用**同一个函数**，避免两处口径不一致。
    """
    if terminated:
        return CONTRACT_TERMINATED
    if end_date is None:
        return CONTRACT_ACTIVE  # 无固定期限
    if today > end_date:
        return CONTRACT_EXPIRED
    if today >= end_date - timedelta(days=warn_days):
        return CONTRACT_EXPIRING
    return CONTRACT_ACTIVE


def expiring_contracts(
    contracts, *, today: date, warn_days: int = 30
) -> list[dict]:
    """筛出需要预警的合同。

    返回按到期日升序（最紧急的排最前，HR 才知道先处理谁）。
    """
    out = []
    for c in contracts:
        if c.get("terminated"):
            continue
        st = contract_status(
            start_date=c.get("start_date") or today,
            end_date=c.get("end_date"),
            today=today,
            warn_days=warn_days,
        )
        if st in (CONTRACT_EXPIRING, CONTRACT_EXPIRED):
            end_date = c.get("end_date")
            out.append(
                {
                    "employee_id": c.get("employee_id"),
                    "employee_name": c.get("employee_name"),
                    "contract_no": c.get("contract_no"),
                    "status": st,
                    "end_date": end_date,
                    "days_left": (end_date - today).days if end_date else None,
                }
            )
    # 剩余天数少的排前面；已过期（负数）最优先
    out.sort(key=lambda x: x["days_left"] if x["days_left"] is not None else 9999)
    return out


def tenure(hire_date: date, leave_date: date | None, today: date) -> dict:
    """司龄。用于花名册展示。"""
    end = leave_date or today
    if end < hire_date:
        end = hire_date
    days = (end - hire_date).days
    return {
        "days": days,
        "years": days // 365,
        "months": (days % 365) // 30,
        "text": f"{(days // 365)} 年 {(days % 365) // 30} 个月",
    }
