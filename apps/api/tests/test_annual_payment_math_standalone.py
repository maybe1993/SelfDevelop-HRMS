"""独立计算样例，服务器以unittest执行，不使用业务数据库。"""
import importlib.util
import sys
import unittest
from datetime import date
from decimal import Decimal as D
from pathlib import Path

spec = importlib.util.spec_from_file_location("annual_payment_math", Path(__file__).resolve().parents[1] / "app/services/annual_payment_math.py")
m = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = m
spec.loader.exec_module(m)
S = m.AnnualSalarySegment

class AnnualMathTests(unittest.TestCase):
    def test_full_year_and_new_year_clipping(self):
        self.assertEqual(m.earned_annual_amount(2026, [S(date(2025, 1, 1), date(2027, 2, 1), D("120000"))]), D("120000.00"))
    def test_mid_month_salary_change(self):
        self.assertEqual(m.earned_annual_amount(2026, [S(date(2026, 1, 1), date(2026, 1, 16), D("120000")), S(date(2026, 1, 16), date(2026, 2, 1), D("240000"))]), D("15161.29"))
    def test_leap_month_partial_employment(self):
        self.assertEqual(m.earned_annual_amount(2024, [S(date(2024, 2, 15), date(2024, 3, 1), D("120000"))]), D("5172.41"))
    def test_disjoint_employment(self):
        self.assertEqual(m.earned_annual_amount(2026, [S(date(2026, 1, 1), date(2026, 2, 1), D("120000")), S(date(2026, 12, 1), date(2027, 1, 1), D("120000"))]), D("20000.00"))
    def test_zero_and_empty(self):
        self.assertEqual(m.earned_annual_amount(2026, []), D("0.00"))
        self.assertEqual(m.earned_annual_amount(2026, [S(date(2026, 1, 1), date(2027, 1, 1), D("0"))]), D("0.00"))
    def test_overlap_and_bad_ranges(self):
        for ranges in [[S(date(2026, 1, 1), date(2026, 2, 1), D("1")), S(date(2026, 1, 31), date(2026, 2, 2), D("2"))], [S(date(2026, 2, 1), date(2026, 2, 1), D("1"))]]:
            with self.subTest(ranges=ranges), self.assertRaises(ValueError): m.earned_annual_amount(2026, ranges)
    def test_custom_months_and_ratios(self):
        self.assertEqual(m.allocate_annual_amount(D("100.00"), [(11,D(".2")),(2,D(".1")),(8,D(".7"))]), {2:D("10.00"),8:D("70.00"),11:D("20.00")})
    def test_twelve_months_tiny_amount_never_negative(self):
        result=m.allocate_annual_amount(D("0.07"), [(x,D(".08")) for x in range(1,12)] + [(12,D(".12"))])
        self.assertEqual(sum(result.values()),D(".07"))
        self.assertTrue(all(v>=0 for v in result.values()))
    def test_last_month_receives_rounding_remainder(self):
        self.assertEqual(m.allocate_annual_amount(D("1.00"),[(3,D(".3333")),(6,D(".3333")),(9,D(".3334"))]),{3:D(".33"),6:D(".33"),9:D(".34")})
    def test_zero_amount_valid_plan(self):
        self.assertEqual(m.allocate_annual_amount(D("0.00"),[(8,D("1"))]),{8:D("0.00")})
    def test_bad_plans_rejected(self):
        cases=[[],[(1,D(".5"))],[(1,D("1.1"))],[(1,D("0"))],[(1,D("-.1"))],[(1,D(".5")),(1,D(".5"))],[(0,D("1"))],[(13,D("1"))],[(True,D("1"))],[(1,D("NaN"))],[(1,D("Infinity"))],[(1,1.0)]]
        for plan in cases:
            with self.subTest(plan=plan),self.assertRaises(ValueError):m.allocate_annual_amount(D("100"),plan)
    def test_daily_basis_separate_and_zero_ratio(self):
        self.assertEqual(m.daily_monthly_basis(D("120000"),D("1")),D("10000.00"))
        self.assertEqual(m.daily_monthly_basis(D("120000"),D(".5")),D("5000.00"))
        self.assertEqual(m.daily_monthly_basis(D("120000"),D("0")),D("0.00"))
    def test_bad_numbers_rejected(self):
        for value in [D("NaN"),D("Infinity"),D("-1"),1.0,D("1000000000000")]:
            with self.subTest(value=value),self.assertRaises(ValueError):m.daily_monthly_basis(value,D("1"))
        with self.assertRaises(ValueError):m.allocate_annual_amount(D("1.001"),[(1,D("1"))])
        with self.assertRaises(ValueError):m.daily_monthly_basis(D("1"),D("1.01"))
    def test_invalid_year_rejected(self):
        for year in [0,9999,True,2026.0]:
            with self.subTest(year=year),self.assertRaises(ValueError):m.earned_annual_amount(year,[])

if __name__ == "__main__": unittest.main()
