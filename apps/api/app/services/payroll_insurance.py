"""社保公积金与工资折算。

对应 docs/design/payroll-engine.md §7.1 与 §6。

两条硬性要求：
1. **比例全部来自配置**，计算路径不硬编码任何比例（用户明确要求可配置）。
   新增城市只需新增一条生效日期化的政策记录。
2. **入离职按实际考勤工时折算**——不能按整月发，否则月中入离职的人会多拿或少拿。
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal


def q2(v: Decimal) -> Decimal:
    return v.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class InsuranceRuleError(Exception):
    """社保规则缺失或不合法（fail-safe）。"""


class PayrollBasisError(Exception):
    """薪资折算参数不合法（fail-safe）。

    与社保错误分开：调用方需要能区分"社保政策缺失"和"折算参数错误"，
    否则 HR 看到的是无法定位的报错。
    """


@dataclass(frozen=True)
class InsuranceRate:
    """某个险种的一条参保地规则（按生效日期化）。"""

    kind: str                 # pension养老/medical医疗/unemployment失业/work_injury工伤/maternity生育/housing公积金
    employee_rate: Decimal    # 个人比例
    employer_rate: Decimal    # 单位比例
    base_floor: Decimal       # 基数下限
    base_ceiling: Decimal     # 基数上限


@dataclass(frozen=True)
class InsurancePolicy:
    """某参保地的一组规则（生效日期化版本）。"""

    code: str
    name: str
    effective_from: object    # date
    rates: tuple[InsuranceRate, ...]

    def rate_for(self, kind: str) -> InsuranceRate:
        hits = [r for r in self.rates if r.kind == kind]
        if not hits:
            raise InsuranceRuleError(
                f"参保地「{self.name}」缺少「{kind}」的费率配置，"
                f"已有：{[r.kind for r in self.rates]}。请补全后再算薪。"
            )
        if len(hits) > 1:
            raise InsuranceRuleError(f"参保地「{self.name}」的「{kind}」重复配置")
        return hits[0]


def clamp_base(declared_base: Decimal, rate: InsuranceRate) -> Decimal:
    """缴费基数 = CLAMP(申报基数, 下限, 上限)。

    上下限来自参保地政策，不硬编码。
    """
    if declared_base < 0:
        raise InsuranceRuleError(f"申报基数不能为负：{declared_base}")
    if declared_base < rate.base_floor:
        return rate.base_floor
    if declared_base > rate.base_ceiling:
        return rate.base_ceiling
    return declared_base


@dataclass
class InsuranceResult:
    """个人与单位应缴（可解释：含每个险种的分项）。"""

    items: dict[str, Decimal]
    employee_total: Decimal
    employer_total: Decimal
    base_used: Decimal

    def to_dict(self) -> dict:
        return {
            "base_used": str(self.base_used),
            "employee_total": str(self.employee_total),
            "employer_total": str(self.employer_total),
            "items": {k: str(v) for k, v in self.items.items()},
        }


def compute_insurance(
    policy: InsurancePolicy, declared_base: Decimal
) -> InsuranceResult:
    """按参保地规则计算各险种个人/单位金额。

    个人与单位分别合计——不能只算个人而丢掉单位部分，
    否则单位缴费成本算不准。
    """
    items: dict[str, Decimal] = {}
    emp_total = Decimal("0")
    er_total = Decimal("0")
    base_used = Decimal("0")

    for rate in policy.rates:
        base = clamp_base(declared_base, rate)
        base_used = base
        emp = q2(base * rate.employee_rate)
        er = q2(base * rate.employer_rate)
        items[f"{rate.kind}_employee"] = emp
        items[f"{rate.kind}_employer"] = er
        emp_total += emp
        er_total += er

    return InsuranceResult(
        items=items,
        employee_total=q2(emp_total),
        employer_total=q2(er_total),
        base_used=base_used,
    )


# ---------- 工资折算 ----------
@dataclass(frozen=True)
class Workload:
    """某员工的当月出勤口径。"""

    work_date: object        # 结算日
    standard_workdays: Decimal
    daily_work_hours: Decimal
    actual_work_minutes: int = 0        # 实际出勤分钟
    standard_minutes: int = 0           # 应出勤分钟
    # 入离职折算：实际在册天数（非出勤口径）
    employed_days: int = 0
    calendar_days: int = 0              # 当月自然天数

    def is_partial_month(self) -> bool:
        """是否需要按在册天数折算（月中入职/离职）。"""
        return 0 < self.calendar_days and self.employed_days < self.calendar_days


def proration_factor(w: Workload) -> Decimal:
    """出勤折算系数。

    - 全月在职且出勤正常 → 1
    - 出勤不足（有旷工/请假/迟到）→ 按实际工时比
    - 月中入职/离职 → 按在册天数比
    两者同时出现时取**较小**值——不能让两项折算叠加把人算成负工资。
    """
    factors: list[Decimal] = []

    if w.is_partial_month():
        factors.append(Decimal(w.employed_days) / Decimal(w.calendar_days))

    if w.standard_minutes > 0:
        ratio = Decimal(w.actual_work_minutes) / Decimal(w.standard_minutes)
        if ratio > 1:
            ratio = Decimal("1")   # 加班不导致基本工资上浮
        factors.append(ratio)

    if not factors:
        return Decimal("1")

    factor = min(factors)
    if factor < 0:
        factor = Decimal("0")
    if factor > 1:
        factor = Decimal("1")
    return factor.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def prorate(amount: Decimal, factor: Decimal) -> Decimal:
    return q2(amount * factor)


def daily_rate(monthly_salary: Decimal, standard_workdays: Decimal) -> Decimal:
    """日薪 = 月薪 ÷ 月工作日（21.71 可配置）。"""
    if standard_workdays <= 0:
        raise PayrollBasisError(f"月工作日必须大于 0，收到 {standard_workdays}")
    return q2(monthly_salary / standard_workdays)


def hourly_rate(monthly_salary: Decimal, standard_workdays: Decimal,
                daily_work_hours: Decimal) -> Decimal:
    """时薪 = 日薪 ÷ 每日标准工时。

    注意：加班费另用 21.75 作为月计薪天数（法定口径），
    与折算用的 21.71 不同，两者不可混用。
    """
    if daily_work_hours <= 0:
        raise PayrollBasisError(f"每日标准工时必须大于 0，收到 {daily_work_hours}")
    return q2(monthly_salary / standard_workdays / daily_work_hours)


def annual_to_monthly(
    annual_salary: Decimal, payout_mode: str = "monthly",
    monthly_ratio: Decimal = Decimal("1.0"),
) -> Decimal:
    """年薪折月发。

    - monthly：全额按月发
    - bimonthly：按 monthly_ratio 月发，其余年底发（用户确认的 50/50 场景）
    - quarterly：按季度发
    """
    if payout_mode == "monthly":
        return q2(annual_salary / 12)
    if payout_mode == "bimonthly":
        return q2(annual_salary * monthly_ratio / 12)
    if payout_mode == "quarterly":
        return q2(annual_salary / 4)
    raise PayrollBasisError(f"未知的年薪发放方式「{payout_mode}」")


def overtime_pay(
    *, hourly: Decimal, workday_minutes: int, restday_minutes: int,
    holiday_minutes: int, workday_rate: Decimal, restday_rate: Decimal,
    holiday_rate: Decimal,
) -> dict[str, Decimal]:
    """加班费：三分独立计算（工作日 1.5 / 休息日 2 / 法定 3，可配置）。

    返回分项，便于工资条溯源——HR 要能回答"这笔加班费怎么来的"。
    """
    def part(minutes: int, rate: Decimal) -> Decimal:
        if minutes <= 0:
            return Decimal("0.00")
        return q2(hourly * (Decimal(minutes) / Decimal(60)) * rate)

    wd = part(workday_minutes, workday_rate)
    rd = part(restday_minutes, restday_rate)
    hd = part(holiday_minutes, holiday_rate)
    return {
        "workday": wd, "restday": rd, "holiday": hd,
        "total": q2(wd + rd + hd),
    }
