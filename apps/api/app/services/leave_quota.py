"""假期额度服务（W13 反馈④⑤⑩：年假额度计算方式、调休额度、额度账本）。

纯逻辑部分（tenure 分档计算、调休额度换算）在此，端点保持薄。
"""
from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal


def parse_tenure_rules(rules_json: str | None) -> list[dict]:
    """解析司龄分档 JSON → [{"years": int, "days": float}, ...]（按年限升序）。"""
    if not rules_json:
        return []
    try:
        raw = json.loads(rules_json)
    except (TypeError, ValueError):
        return []
    out = []
    for r in raw if isinstance(raw, list) else []:
        try:
            out.append({"years": int(r["years"]), "days": float(r["days"])})
        except (KeyError, TypeError, ValueError):
            continue
    return sorted(out, key=lambda x: x["years"])


def annual_quota_by_tenure(
    hire_date: date | None, rules: list[dict], *, on_date: date | None = None
) -> Decimal:
    """按司龄计算年假额度（反馈④：年假额度有计算依据）。

    规则：入职满 N 年后享受对应档位额度（取满足条件的最高档）。
    例：rules=[{years:1,days:5},{years:10,days:10}]，
    司龄 3 年 → 5 天；司龄 12 年 → 10 天；不满 1 年 → 0。
    """
    if hire_date is None or not rules:
        return Decimal("0")
    ref = on_date or date.today()
    tenure_years = (ref - hire_date).days / 365.25
    granted = Decimal("0")
    for r in rules:
        if tenure_years >= r["years"]:
            granted = Decimal(str(r["days"]))
    return granted


def compensatory_quota_from_overtime(
    ot_minutes_by_type: dict[str, int],
    *,
    ot_scope: str | None,
    ratio: Decimal,
) -> Decimal:
    """调休额度 = 已批准加班（可按类型过滤）× 换算比例（反馈⑤）。

    ot_minutes_by_type: {"workday": 分, "restday": 分, "holiday": 分}
    ot_scope: all/workday/restday/holiday/None(=all)
    返回调休天数（8 小时 = 1 天，向下取整到 0.5）。
    """
    scope = ot_scope or "all"
    if scope == "all":
        total = sum(ot_minutes_by_type.values())
    else:
        total = ot_minutes_by_type.get(scope, 0)
    hours = Decimal(total) / Decimal(60)
    days = hours * ratio / Decimal(8)
    # 0.5 天粒度向下取整
    return (days * 2).to_integral_value(rounding="ROUND_DOWN") / 2


def month_period(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def period_bounds(period: str) -> tuple[date, date]:
    """'2026-10' → (2026-10-01, 2026-10-31)。"""
    year, month = int(period[:4]), int(period[5:7])
    if month == 12:
        end = date(year, 12, 31)
    else:
        end = date(year, month + 1, 1).toordinal() - 1
        end = date.fromordinal(end)
    return date(year, month, 1), end
