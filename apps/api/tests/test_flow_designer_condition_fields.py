from app.services.expr import evaluate_condition
from app.services.request_contract import condition_fields, normalize_detail


def test_conditions_use_actual_normalized_amount_and_duration():
    for kind, key, payload in [
        ("salary_adjust", "new_amount", dict(salary_kind="monthly", new_amount="4000.50", effective_date="2026-12-16", expected_salary_version="a"*64)),
        ("overtime", "hours", dict(ot_date="2026-12-01", start_time="18:00", end_time="20:00", hours=2, ot_kind="workday")),
        ("leave", "days", dict(start_date="2026-12-01", end_date="2026-12-02", days="2", leave_type="annual")),
    ]:
        form = normalize_detail(kind, payload)
        assert [item["value"] for item in condition_fields(kind)] == [key]
        assert evaluate_condition(f"({key} + 0) == {form[key]}", form)
        assert evaluate_condition(f"{key} > 0", form)
        assert not evaluate_condition(f"({key} + 0) != {form[key]}", form)
    assert condition_fields("training") == []
    assert condition_fields("si_change") == []
    assert condition_fields("compensatory") == [{"value": "hours", "label": "小时数"}]
