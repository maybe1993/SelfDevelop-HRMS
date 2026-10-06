"""W6 社保福利服务：政策装配、区间命中、算薪联动。

设计对应 docs/design/payroll-engine.md §7：
- 缴费基数 = CLAMP(申报基数, 下限, 上限)，比例全部来自生效日期化政策
- 参保规则缺失/区间未覆盖 → **报错阻断**（P6），绝不静默按 0 算
- 算薪输入装配：按 (员工, 算薪月) 命中 employee_insurance 区间，
  再取该日**已生效的最新**政策版本

本模块只做装配与判定（不依赖 FastAPI），API 层负责查询与装配后调用。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from app.services.payroll_insurance import (
    InsurancePolicy,
    InsuranceRate,
    compute_insurance,
)

# 险种清单（政策配置完整性校验用）
REQUIRED_KINDS = (
    "pension",        # 养老
    "medical",        # 医疗
    "unemployment",   # 失业
    "work_injury",    # 工伤
    "maternity",      # 生育
    "housing",        # 住房公积金
)

KIND_LABELS = {
    "pension": "养老",
    "medical": "医疗",
    "unemployment": "失业",
    "work_injury": "工伤",
    "maternity": "生育",
    "housing": "公积金",
}


class InsuranceConfigError(Exception):
    """参保配置问题（缺政策/缺险种/区间未覆盖）——阻断算薪。"""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class EmployeeEnrollment:
    """员工参保信息（装配后的视图）。"""

    employee_id: int
    policy_code: str
    policy_name: str
    declared_base: Decimal


def validate_policy_rates(rates: list[tuple[str, Decimal, Decimal, Decimal, Decimal]]) -> None:
    """保存政策前校验：险种齐全、比例 0~1、下限 ≤ 上限。

    rates: (kind, employee_rate, employer_rate, base_floor, base_ceiling)
    提前拦截配置错误，避免算薪时才炸（错误离源头越近越容易改）。
    """
    kinds = [r[0] for r in rates]
    unknown = [k for k in kinds if k not in KIND_LABELS]
    if unknown:
        raise InsuranceConfigError(
            f"未知险种编码：{unknown}。可用：{sorted(KIND_LABELS)}"
        )
    missing = [KIND_LABELS[k] for k in REQUIRED_KINDS if k not in kinds]
    if missing:
        raise InsuranceConfigError(
            f"缺少险种费率：{missing}。六个险种必须配齐（公积金视同险种配置），"
            f"否则该参保地员工算薪会被阻断。"
        )
    if len(kinds) != len(set(kinds)):
        raise InsuranceConfigError("险种重复配置")

    for kind, er, cr, floor, ceiling in rates:
        label = KIND_LABELS[kind]
        if not (Decimal("0") <= er <= Decimal("1")):
            raise InsuranceConfigError(f"{label}个人比例必须在 0~1 之间，收到 {er}")
        if not (Decimal("0") <= cr <= Decimal("1")):
            raise InsuranceConfigError(f"{label}单位比例必须在 0~1 之间，收到 {cr}")
        if floor <= 0:
            raise InsuranceConfigError(f"{label}基数下限必须大于 0")
        if floor > ceiling:
            raise InsuranceConfigError(
                f"{label}基数下限({floor})大于上限({ceiling})，请核对政策原文"
            )


def assemble_policy(
    policy_row,
    rate_rows: list,
) -> InsurancePolicy:
    """DB 行 → 纯函数引擎的 InsurancePolicy。"""
    rates = tuple(
        InsuranceRate(
            kind=r.kind,
            employee_rate=Decimal(r.employee_rate),
            employer_rate=Decimal(r.employer_rate),
            base_floor=Decimal(r.base_floor),
            base_ceiling=Decimal(r.base_ceiling),
        )
        for r in rate_rows
    )
    return InsurancePolicy(
        code=policy_row.code,
        name=policy_row.name,
        effective_from=policy_row.effective_from,
        rates=rates,
    )


def hit_enrollment(
    enrollments: list,
    employee_id: int,
    on_date: date,
):
    """按日期命中员工参保区间 [from, to)。

    返回命中的行；未命中返回 None（调用方阻断算薪）。
    """
    for e in enrollments:
        if e.employee_id != employee_id:
            continue
        if e.effective_from <= on_date and (
            e.effective_to is None or on_date < e.effective_to
        ):
            return e
    return None


def pick_policy(
    policies: list,
    on_date: date,
):
    """取 on_date 时**已生效**的最新政策版本（同一 code 取最新生效日）。"""
    hits = [p for p in policies if p.effective_from <= on_date]
    if not hits:
        return None
    hits.sort(key=lambda p: p.effective_from, reverse=True)
    return hits[0]


def calc_employee_insurance(
    *,
    policy: InsurancePolicy,
    declared_base: Decimal,
) -> dict:
    """单员工社保计算。

    口径（服务器 E2E 实测发现混算缺陷后修正）：
    - si_*：五险（养老/医疗/失业/工伤/生育）
    - hf_*：住房公积金**单独合计**——个税专项扣除与工资单展示
      都要求社保与公积金分开列，混在一起会导致个税基数口径错误。
    """
    result = compute_insurance(policy, declared_base)
    si_emp = Decimal("0")
    si_erp = Decimal("0")
    hf_emp = Decimal("0")
    hf_erp = Decimal("0")
    for kind, v in result.items.items():
        if kind.startswith("housing_"):
            if kind.endswith("_employee"):
                hf_emp += Decimal(v)
            else:
                hf_erp += Decimal(v)
        elif kind.endswith("_employee"):
            si_emp += Decimal(v)
        else:
            si_erp += Decimal(v)
    return {
        "base_used": str(result.base_used),
        # 五险合计（不含公积金）
        "si_employee": str(si_emp),
        "si_employer": str(si_erp),
        # 公积金合计
        "hf_employee": str(hf_emp),
        "hf_employer": str(hf_erp),
        # 保留全口径合计（单位成本 = 五险 + 公积金）
        "employee_total": str(result.employee_total),
        "employer_total": str(result.employer_total),
        "items": result.items,
    }
