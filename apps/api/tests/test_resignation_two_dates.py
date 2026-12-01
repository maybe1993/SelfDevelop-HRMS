"""通过员工申请、主管审批、HR花名册和到期任务检查离职双日期。"""
from datetime import timedelta
import pytest
from app.services import personnel_approval_effects as effects
from tests.test_personnel_approval_effects import (
    accounts, training_writer, payroll_transactions, training_flow_case, personnel_case,
    request_body, submit, act, detail, clock)


pytestmark = pytest.mark.parametrize('training_flow_case', [{'employee:view_dates': {'approval': 'visible'}}], indirect=True)


async def profile(s):
    response = await s.admin.get(f'/api/v1/hr/employees/{s.people[0]}')
    assert response.status_code == 200
    return response.json()


@pytest.mark.asyncio
@pytest.mark.parametrize('cancel', [True, False])
async def test_approved_departure_records_both_dates_and_stops_after_last_workday(personnel_case, monkeypatch, cancel):
    s = personnel_case
    work = effects.shanghai_today() + timedelta(days=10)
    pay = work + timedelta(days=11)
    values = {'last_work_date': str(work), 'last_pay_date': str(pay)}
    iid = await submit(s, 'resign', detail=values)
    original = await profile(s)
    assert original['leave_date'] is None and original['last_pay_date'] is None
    response = await act(s, iid)
    assert response.status_code == 200, response.text
    approved = await detail(s, iid)
    assert approved['personnel_effect']['last_pay_date'] == str(pay)
    assert approved['personnel_effect']['last_work_date'] == str(work)
    record = await profile(s)
    assert record['leave_date'] == str(work) and record['last_pay_date'] == str(pay)
    assert record['status'] == original['status']
    if cancel:
        response = await s.admin.post(f"/api/v1/hr/personnel-effects/{approved['personnel_effect']['id']}/cancel",
                                      json={'reason':'本批离职安排已变更'})
        assert response.status_code == 200, response.text
        record = await profile(s)
        assert record['leave_date'] is None and record['last_pay_date'] is None
        assert (await detail(s, iid))['personnel_effect']['status'] == 'cancelled'
        return
    monkeypatch.setattr(effects, 'shanghai_today', lambda: work)
    await clock(s, monkeypatch)
    assert (await profile(s))['status'] == original['status']
    monkeypatch.setattr(effects, 'shanghai_today', lambda: work + timedelta(days=1))
    await clock(s, monkeypatch)
    await clock(s, monkeypatch)
    record = await profile(s)
    assert record['status'] == 'left' and record['last_pay_date'] == str(pay)
    events = [event for event in record['lifecycle'] if event['action'] == 'resign']
    assert len(events) == 1 and events[0]['effective_date'] == str(work)


@pytest.mark.asyncio
async def test_hr_can_register_future_departure_without_ending_current_work(personnel_case, monkeypatch):
    s = personnel_case
    work = effects.shanghai_today() + timedelta(days=10)
    pay = work + timedelta(days=2)
    url = f'/api/v1/hr/employees/{s.people[0]}/lifecycle'
    assert (await s.admin.post(url, json={'action':'resign','effective_date':str(work)})).status_code == 422
    original = await profile(s)
    response = await s.admin.post(url, json={'action':'resign','effective_date':str(work),'last_pay_date':str(pay)})
    assert response.status_code == 200, response.text
    assert response.json()['status_after'] == original['status']
    assert (await profile(s))['last_pay_date'] == str(pay)
    monkeypatch.setattr(effects, 'shanghai_today', lambda: work + timedelta(days=1))
    await clock(s, monkeypatch)
    await clock(s, monkeypatch)
    actual = await profile(s)
    assert actual['status'] == 'left' and actual['leave_date'] == str(work)
    assert [e['action'] for e in actual['lifecycle']].count('resign') == 1


@pytest.mark.asyncio
async def test_rejected_application_leaves_work_and_salary_dates_alone(personnel_case):
    s = personnel_case
    work = effects.shanghai_today() + timedelta(days=8)
    response = await s.tf_worker.post('/api/v1/my/requests', json=request_body(s, 'resign', detail={'last_work_date':str(work)}))
    assert response.status_code in (400, 422)
    iid = await submit(s, 'resign', detail={'last_work_date':str(work), 'last_pay_date':str(work)})
    assert (await act(s, iid, 'reject')).status_code == 200
    record = await profile(s)
    assert record['leave_date'] is None and record['last_pay_date'] is None
