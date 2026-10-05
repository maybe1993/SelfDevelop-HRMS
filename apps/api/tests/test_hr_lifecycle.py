"""人事生命周期规则测试。

重点：非法迁移必须被拒绝（fail-closed）。
员工状态错了 → 社保、算薪全错，比登录报错严重得多。
"""
from dataclasses import dataclass
from datetime import date, timedelta

import pytest

from app.services.hr_lifecycle import (
    ALLOWED_TRANSITIONS,
    CONTRACT_ACTIVE,
    CONTRACT_EXPIRED,
    CONTRACT_EXPIRING,
    CONTRACT_TERMINATED,
    EVENT_CONFIRM,
    EVENT_HIRE,
    EVENT_REHIRE,
    EVENT_RESIGN,
    EVENT_TRANSFER,
    STATUS_ACTIVE,
    STATUS_LEFT,
    STATUS_PROBATION,
    InvalidTransition,
    apply_event,
    can_transition,
    contract_status,
    expiring_contracts,
    next_status,
    probation_due,
    tenure,
)


@dataclass
class FakeEmp:
    status: str = STATUS_PROBATION
    hire_date: object = None
    leave_date: object = None
    department_id: object = None
    position_id: object = None


TODAY = date(2026, 10, 5)


class TestAllowedTransitions:
    def test_hire_from_empty(self):
        assert next_status("", EVENT_HIRE) == STATUS_PROBATION

    def test_confirm_probation_to_active(self):
        assert next_status(STATUS_PROBATION, EVENT_CONFIRM) == STATUS_ACTIVE

    def test_resign_from_active(self):
        assert next_status(STATUS_ACTIVE, EVENT_RESIGN) == STATUS_LEFT

    def test_resign_during_probation(self):
        """试用期未转正即离职是合法的（试用期辞退）。"""
        assert next_status(STATUS_PROBATION, EVENT_RESIGN) == STATUS_LEFT

    def test_rehire_from_left(self):
        assert next_status(STATUS_LEFT, EVENT_REHIRE) == STATUS_PROBATION

    def test_cannot_confirm_active_again(self):
        """已转正者不能重复转正（否则档案被反复改写）。"""
        assert not can_transition(STATUS_ACTIVE, EVENT_CONFIRM)

    def test_cannot_confirm_left(self):
        assert not can_transition(STATUS_LEFT, EVENT_CONFIRM)

    def test_cannot_resign_twice(self):
        assert not can_transition(STATUS_LEFT, EVENT_RESIGN)

    def test_cannot_hire_when_already_employed(self):
        assert not can_transition(STATUS_ACTIVE, EVENT_HIRE)

    def test_transfer_preserves_status(self):
        assert can_transition(STATUS_ACTIVE, EVENT_TRANSFER)
        assert can_transition(STATUS_PROBATION, EVENT_TRANSFER)

    def test_cannot_transfer_left_employee(self):
        """离职员工不能被调动——否则会静默修改已离职者的档案。"""
        assert not can_transition(STATUS_LEFT, EVENT_TRANSFER)

    def test_transfer_left_employee_raises(self):
        emp = FakeEmp(status=STATUS_LEFT, department_id=1)
        with pytest.raises(InvalidTransition):
            apply_event(emp, EVENT_TRANSFER, effective_date=TODAY, department_id=9)
        assert emp.department_id == 1, "离职员工的档案被改动了"


class TestHireFromEmptyState:
    """首次入职的起始状态是空串，必须是合法起点。"""

    def test_next_status_allows_empty(self):
        # 服务器实测：迁移表允许 ("", hire)，但状态白名单不含 "",
        # 若先校验状态再查表，首次入职会被误拒。
        assert next_status("", EVENT_HIRE) == STATUS_PROBATION

    def test_can_transition_allows_empty(self):
        assert can_transition("", EVENT_HIRE)

    def test_apply_hire_from_empty(self):
        emp = FakeEmp(status="")
        apply_event(emp, EVENT_HIRE, effective_date=TODAY)
        assert emp.status == STATUS_PROBATION
        assert emp.hire_date == TODAY


class TestInvalidTransitionFailsClosed:
    """非法迁移必须抛错，不能静默放行。"""

    def test_illegal_action_raises(self):
        with pytest.raises(InvalidTransition):
            next_status(STATUS_ACTIVE, EVENT_CONFIRM)

    def test_error_message_is_readable(self):
        """错误文案要给 HR 看，不能是"NoneType has no attribute"。"""
        with pytest.raises(InvalidTransition) as e:
            next_status(STATUS_LEFT, EVENT_CONFIRM)
        assert "离职" in str(e.value)

    def test_unknown_status_raises(self):
        with pytest.raises(InvalidTransition):
            next_status("nonexistent", EVENT_CONFIRM)

    def test_illegal_action_leaves_state_unchanged(self):
        """关键：非法操作后员工状态不能被改动。"""
        emp = FakeEmp(status=STATUS_ACTIVE)
        with pytest.raises(InvalidTransition):
            apply_event(emp, EVENT_CONFIRM, effective_date=TODAY)
        assert emp.status == STATUS_ACTIVE, "非法迁移后状态被改动了"


class TestApplyEvent:
    def test_hire_sets_hire_date(self):
        emp = FakeEmp(status="")
        apply_event(emp, EVENT_HIRE, effective_date=TODAY)
        assert emp.status == STATUS_PROBATION
        assert emp.hire_date == TODAY

    def test_confirm_sets_active(self):
        emp = FakeEmp(status=STATUS_PROBATION, hire_date=TODAY)
        apply_event(emp, EVENT_CONFIRM, effective_date=TODAY)
        assert emp.status == STATUS_ACTIVE

    def test_resign_sets_leave_date(self):
        emp = FakeEmp(status=STATUS_ACTIVE, hire_date=date(2024, 1, 1))
        apply_event(emp, EVENT_RESIGN, effective_date=TODAY)
        assert emp.status == STATUS_LEFT
        assert emp.leave_date == TODAY

    def test_transfer_updates_department(self):
        emp = FakeEmp(status=STATUS_ACTIVE, department_id=1)
        apply_event(emp, EVENT_TRANSFER, effective_date=TODAY, department_id=2)
        assert emp.department_id == 2

    def test_transfer_keeps_status(self):
        """调动不改变在职状态。"""
        emp = FakeEmp(status=STATUS_ACTIVE)
        apply_event(emp, EVENT_TRANSFER, effective_date=TODAY, department_id=9)
        assert emp.status == STATUS_ACTIVE

    def test_transfer_ignores_none(self):
        emp = FakeEmp(status=STATUS_ACTIVE, department_id=1)
        apply_event(emp, EVENT_TRANSFER, effective_date=TODAY, department_id=None)
        assert emp.department_id == 1, "None 不应覆盖已有值"

    def test_rehire_clears_leave_date(self):
        """返聘必须清空离职日期，否则司龄/在职判断会错。"""
        emp = FakeEmp(status=STATUS_LEFT, hire_date=date(2020, 1, 1),
                      leave_date=date(2024, 6, 1))
        apply_event(emp, EVENT_REHIRE, effective_date=TODAY)
        assert emp.status == STATUS_PROBATION
        assert emp.leave_date is None
        assert emp.hire_date == TODAY


class TestProbation:
    def test_three_months(self):
        assert probation_due(date(2026, 1, 5), 3) == date(2026, 1, 5) + timedelta(days=90)

    def test_zero_months_rejected(self):
        with pytest.raises(ValueError):
            probation_due(date(2026, 1, 5), 0)

    def test_negative_rejected(self):
        with pytest.raises(ValueError):
            probation_due(date(2026, 1, 5), -3)


class TestContractStatus:
    def test_open_ended_is_active(self):
        assert contract_status(
            start_date=date(2026, 1, 1), end_date=None, today=TODAY
        ) == CONTRACT_ACTIVE

    def test_far_from_expiry(self):
        assert contract_status(
            start_date=date(2026, 1, 1), end_date=date(2027, 1, 1), today=TODAY
        ) == CONTRACT_ACTIVE

    def test_within_warning_window(self):
        """到期前 30 天内应预警。"""
        end = TODAY + timedelta(days=10)
        assert contract_status(
            start_date=date(2026, 1, 1), end_date=end, today=TODAY
        ) == CONTRACT_EXPIRING

    def test_exactly_at_boundary(self):
        end = TODAY + timedelta(days=30)
        assert contract_status(
            start_date=date(2026, 1, 1), end_date=end, today=TODAY
        ) == CONTRACT_EXPIRING

    def test_one_day_outside_window(self):
        end = TODAY + timedelta(days=31)
        assert contract_status(
            start_date=date(2026, 1, 1), end_date=end, today=TODAY
        ) == CONTRACT_ACTIVE

    def test_already_expired(self):
        end = TODAY - timedelta(days=1)
        assert contract_status(
            start_date=date(2026, 1, 1), end_date=end, today=TODAY
        ) == CONTRACT_EXPIRED

    def test_terminated_overrides(self):
        """已解除的合同不该再报到期（否则 HR 收到无效预警）。"""
        end = TODAY + timedelta(days=5)
        assert contract_status(
            start_date=date(2026, 1, 1), end_date=end, today=TODAY,
            terminated=True,
        ) == CONTRACT_TERMINATED


class TestExpiringContracts:
    def _c(self, **kw):
        base = {
            "employee_id": 1, "employee_name": "张三", "contract_no": "C001",
            "start_date": date(2026, 1, 1), "end_date": date(2027, 1, 1),
        }
        base.update(kw)
        return base

    def test_no_expiring(self):
        assert expiring_contracts([self._c()], today=TODAY) == []

    def test_expiring_returned(self):
        cs = [self._c(end_date=TODAY + timedelta(days=10))]
        r = expiring_contracts(cs, today=TODAY)
        assert len(r) == 1
        assert r[0]["status"] == CONTRACT_EXPIRING

    def test_expired_returned(self):
        cs = [self._c(end_date=TODAY - timedelta(days=5))]
        r = expiring_contracts(cs, today=TODAY)
        assert r[0]["status"] == CONTRACT_EXPIRED

    def test_most_urgent_first(self):
        """HR 要先处理最紧急的，不能按录入顺序。"""
        cs = [
            self._c(contract_no="FAR", end_date=TODAY + timedelta(days=25)),
            self._c(contract_no="URGENT", end_date=TODAY + timedelta(days=2)),
            self._c(contract_no="EXPIRED", end_date=TODAY - timedelta(days=3)),
        ]
        r = expiring_contracts(cs, today=TODAY)
        assert [x["contract_no"] for x in r] == ["EXPIRED", "URGENT", "FAR"]

    def test_terminated_excluded(self):
        cs = [self._c(end_date=TODAY + timedelta(days=5), terminated=True)]
        assert expiring_contracts(cs, today=TODAY) == []

    def test_open_ended_excluded(self):
        assert expiring_contracts([self._c(end_date=None)], today=TODAY) == []

    def test_days_left_correct(self):
        cs = [self._c(end_date=TODAY + timedelta(days=10))]
        assert expiring_contracts(cs, today=TODAY)[0]["days_left"] == 10

    def test_expired_negative_days(self):
        cs = [self._c(end_date=TODAY - timedelta(days=5))]
        assert expiring_contracts(cs, today=TODAY)[0]["days_left"] == -5


class TestTenure:
    def test_current_employee(self):
        t = tenure(date(2024, 1, 1), None, date(2026, 1, 1))
        assert t["days"] == 731

    def test_left_employee_stops_at_leave(self):
        """离职后司龄不能继续增长。"""
        t = tenure(date(2024, 1, 1), date(2025, 1, 1), date(2026, 1, 1))
        assert t["days"] == 366

    def test_leave_before_hire_does_not_go_negative(self):
        t = tenure(date(2025, 1, 1), date(2024, 1, 1), date(2026, 1, 1))
        assert t["days"] == 0

    def test_text_readable(self):
        assert "年" in tenure(date(2024, 1, 1), None, TODAY)["text"]


class TestTransitionTableIntegrity:
    def test_no_duplicate_transitions(self):
        keys = [t.key() for t in ALLOWED_TRANSITIONS]
        assert len(keys) == len(set(keys)), "迁移表存在重复项，后定义会静默覆盖"

    def test_all_destinations_valid(self):
        for t in ALLOWED_TRANSITIONS:
            assert t.dst in (STATUS_PROBATION, STATUS_ACTIVE, STATUS_LEFT), t
