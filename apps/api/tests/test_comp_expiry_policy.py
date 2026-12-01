from datetime import date
from types import SimpleNamespace

import pytest

from app.services.comp_expiry_policy import expiry_date


def rule(mode, months=0, anchor=None):
    return SimpleNamespace(comp_expiry_mode=mode, expiry_months=months,
                           comp_expiry_month=anchor.month if anchor else None,
                           comp_expiry_anchor_year=anchor.year if anchor else None)


@pytest.mark.parametrize(('policy', 'earned', 'expected'), [
    (rule(None), '2026-12-31', None),
    (rule('rolling_months', 1), '2028-01-31', '2028-02-29'),
    (rule('rolling_months', 24), '2028-02-29', '2030-02-28'),
    (rule('year_end'), '2027-12-31', '2027-12-31'),
    (rule('period_end', 1, date(2026, 12, 1)), '2027-02-25', '2027-02-28'),
    (rule('period_end', 6, date(2027, 6, 1)), '2026-12-31', '2026-12-31'),
    (rule('period_end', 6, date(2027, 6, 1)), '2027-07-01', '2027-12-31'),
    (rule('designated_month', 12, date(2026, 3, 1)), '2027-04-01', '2028-03-31'),
    (rule('designated_month', 24, date(2028, 2, 1)), '2028-03-01', '2030-02-28'),
])
def test_last_usable_day(policy, earned, expected):
    result = expiry_date(policy, date.fromisoformat(earned))
    assert result == (date.fromisoformat(expected) if expected else None)


@pytest.mark.parametrize('policy', [
    rule('rolling_months', 25), rule('period_end', 0, date(2026, 1, 1)),
    rule('period_end', 25, date(2026, 1, 1)), rule('designated_month', 36, date(2026, 1, 1)),
    rule('designated_month', 12), rule('other'),
])
def test_invalid_cycle_needs_review(policy):
    with pytest.raises(ValueError):
        expiry_date(policy, date(2026, 12, 1))
