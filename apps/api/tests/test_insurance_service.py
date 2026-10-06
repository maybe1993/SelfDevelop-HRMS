"""W6 社保福利服务测试。

重点锁定（都直接关系员工到手钱）：
- 配置校验拦截：缺险种/比例越界/下限>上限，全都在保存时挡住
- 区间命中：[from, to) 语义，未覆盖算薪月必须能被识别
- 政策版本选择：同 code 取"已生效的最新"
- CLAMP 行为复用 payroll_insurance，W6 装配层不改变其语义
"""
from datetime import date
from decimal import Decimal as D

import pytest

from app.services.insurance import (
    InsuranceConfigError,
    assemble_policy,
    calc_employee_insurance,
    hit_enrollment,
    pick_policy,
    validate_policy_rates,
)


def full_rates(**over):
    """六个险种齐全的合法费率集，个别项可被覆盖。"""
    base = {
        "pension": ("pension", D("0.08"), D("0.16"), D("4000"), D("30000")),
        "medical": ("medical", D("0.02"), D("0.09"), D("4000"), D("30000")),
        "unemployment": ("unemployment", D("0.005"), D("0.005"), D("4000"), D("30000")),
        "work_injury": ("work_injury", D("0"), D("0.004"), D("4000"), D("30000")),
        "maternity": ("maternity", D("0"), D("0.008"), D("4000"), D("30000")),
        "housing": ("housing", D("0.07"), D("0.07"), D("4000"), D("30000")),
    }
    base.update(over)
    return list(base.values())


class TestValidatePolicyRates:
    def test_valid_passes(self):
        validate_policy_rates(full_rates())

    def test_missing_kind_rejected(self):
        rates = [r for r in full_rates() if r[0] != "housing"]
        with pytest.raises(InsuranceConfigError) as ei:
            validate_policy_rates(rates)
        assert "公积金" in ei.value.message

    def test_unknown_kind_rejected(self):
        with pytest.raises(InsuranceConfigError) as ei:
            validate_policy_rates(full_rates(housing=("whatever", D("0"), D("0"), D("1"), D("2"))))
        assert "未知险种" in ei.value.message

    def test_employee_rate_over_one_rejected(self):
        with pytest.raises(InsuranceConfigError) as ei:
            validate_policy_rates(full_rates(pension=("pension", D("1.5"), D("0.16"), D("4000"), D("30000"))))
        assert "个人比例" in ei.value.message

    def test_negative_rate_rejected(self):
        with pytest.raises(InsuranceConfigError):
            validate_policy_rates(full_rates(medical=("medical", D("-0.02"), D("0.09"), D("4000"), D("30000"))))

    def test_floor_above_ceiling_rejected(self):
        with pytest.raises(InsuranceConfigError) as ei:
            validate_policy_rates(full_rates(housing=("housing", D("0.07"), D("0.07"), D("31000"), D("30000"))))
        assert "下限" in ei.value.message

    def test_duplicate_kind_rejected(self):
        rates = full_rates() + [full_rates()[0]]
        with pytest.raises(InsuranceConfigError):
            validate_policy_rates(rates)


class FakePolicy:
    def __init__(self, code, name, effective_from):
        self.code = code
        self.name = name
        self.effective_from = effective_from


class FakeRate:
    def __init__(self, kind, er, cr, floor, ceiling):
        self.kind = kind
        self.employee_rate = er
        self.employer_rate = cr
        self.base_floor = floor
        self.base_ceiling = ceiling


class FakeEnrollment:
    def __init__(self, employee_id, policy_id, ef, et, base):
        self.employee_id = employee_id
        self.policy_id = policy_id
        self.effective_from = ef
        self.effective_to = et
        self.declared_base = base


class TestAssemblePolicy:
    def test_roundtrip(self):
        policy = assemble_policy(
            FakePolicy("SH-2026", "上海 2026", date(2026, 1, 1)),
            [FakeRate(k, er, cr, fl, ce) for k, er, cr, fl, ce in full_rates()],
        )
        assert policy.code == "SH-2026"
        assert len(policy.rates) == 6
        # 引擎能算：基数 8000 → 养老个人 640
        res = calc_employee_insurance(policy=policy, declared_base=D("8000"))
        assert D(res["items"]["pension_employee"]) == D("640.00")
        assert D(res["items"]["housing_employee"]) == D("560.00")
        # 社保（五险）与公积金分开合计：640+160+40=840 ≠ 1400（混算）
        assert D(res["si_employee"]) == D("840.00")
        assert D(res["hf_employee"]) == D("560.00")
        assert D(res["si_employer"]) == D("2136.00")  # 8000 × (0.16+0.09+0.005+0.004+0.008)


class TestHitEnrollment:
    E = 1

    def test_open_ended_hits(self):
        rows = [FakeEnrollment(self.E, 1, date(2026, 1, 1), None, D("8000"))]
        assert hit_enrollment(rows, self.E, date(2026, 10, 6)) is rows[0]

    def test_interval_half_open(self):
        """[from, to)：to 当日不命中，to 前一日命中。"""
        rows = [FakeEnrollment(self.E, 1, date(2026, 1, 1), date(2026, 7, 1), D("8000"))]
        assert hit_enrollment(rows, self.E, date(2026, 6, 30)) is rows[0]
        assert hit_enrollment(rows, self.E, date(2026, 7, 1)) is None

    def test_other_employee_not_hit(self):
        rows = [FakeEnrollment(2, 1, date(2026, 1, 1), None, D("8000"))]
        assert hit_enrollment(rows, self.E, date(2026, 6, 1)) is None

    def test_gap_detected(self):
        """两段区间之间有空档：空档期必须返回 None（阻断，不拿旧政策凑）。"""
        rows = [
            FakeEnrollment(self.E, 1, date(2026, 1, 1), date(2026, 4, 1), D("8000")),
            FakeEnrollment(self.E, 2, date(2026, 5, 1), None, D("9000")),
        ]
        assert hit_enrollment(rows, self.E, date(2026, 4, 15)) is None


class TestPickPolicy:
    def test_latest_effective_wins(self):
        p2025 = FakePolicy("SH", "上海 2025", date(2025, 7, 1))
        p2026 = FakePolicy("SH", "上海 2026", date(2026, 7, 1))
        assert pick_policy([p2026, p2025], date(2026, 10, 1)) is p2026

    def test_future_policy_ignored(self):
        p2026 = FakePolicy("SH", "上海 2026", date(2026, 7, 1))
        p2027 = FakePolicy("SH", "上海 2027", date(2027, 7, 1))
        assert pick_policy([p2026, p2027], date(2026, 10, 1)) is p2026

    def test_none_effective(self):
        p2027 = FakePolicy("SH", "上海 2027", date(2027, 7, 1))
        assert pick_policy([p2027], date(2026, 10, 1)) is None


class TestClampIntegration:
    def test_base_clamped_to_ceiling(self):
        policy = assemble_policy(
            FakePolicy("SH", "上海", date(2026, 1, 1)),
            [FakeRate(k, er, cr, fl, ce) for k, er, cr, fl, ce in full_rates()],
        )
        # 申报 50000 超上限 30000 → 按上限算
        res = calc_employee_insurance(policy=policy, declared_base=D("50000"))
        assert D(res["base_used"]) == D("30000")
        assert D(res["items"]["pension_employee"]) == D("2400.00")

    def test_base_clamped_to_floor(self):
        policy = assemble_policy(
            FakePolicy("SH", "上海", date(2026, 1, 1)),
            [FakeRate(k, er, cr, fl, ce) for k, er, cr, fl, ce in full_rates()],
        )
        res = calc_employee_insurance(policy=policy, declared_base=D("2000"))
        assert D(res["items"]["pension_employee"]) == D("320.00")  # 4000 × 8%
