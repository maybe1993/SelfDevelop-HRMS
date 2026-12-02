"""普通员工改正加班、调薪和合同后，各步骤按新内容重新办理。"""
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import delete, select

from app.models.approval import FlowActionLog, FlowCC, FlowInstance, FlowNodeDef, FlowNodeInstance
from app.models.approval import FlowTemplate, FlowTemplateVersion, OvertimeApprovalEffect, PublicOutingApprovalEffect
from app.models.attendance import AttendanceChange, AttendanceSpecial
from tests.test_canvas_approval_rework import flow, step
from tests.test_contract_request_business_flow import check_resubmit_views, contract_case, contracts, direct_contract, read_request
from tests.test_contract_request_business_flow import submit as submit_contract, use_contract
from tests.test_hs02_sessions import accounts
from tests.test_payroll_transactions import payroll_transactions
from tests.test_salary_adjust_business_flow import basis, old_wages, salary_case, submit as submit_salary, visible_salary
from tests.test_training_write_access import training_writer
from tests.training_approval_fixtures import same, training_flow_case

pytestmark = pytest.mark.asyncio


def two_steps(s):
    return flow(step('主管初审', s.tf_reviewer_id), step('业务复核', s.tf_reviewer_id))


async def publish_steps(s, tid):
    saved = await s.admin.put(f'/api/v1/flow/templates/{tid}', json={'definition':two_steps(s)})
    assert saved.status_code == 200, saved.text
    published = await s.admin.post(f'/api/v1/flow/templates/{tid}/publish', json={})
    assert published.status_code == 200, published.text


async def correct_and_review(s, submitted, key, new_value, *, extra=None, invalid_change=None):
    assert submitted.status_code == 201, submitted.text
    iid = submitted.json()['instance_id']
    for client in (s.tf_worker, s.tf_reviewer):
        assert not (await client.get('/api/v1/auth/me')).json()['is_super']

    async def current(name):
        res = await s.tf_reviewer.get('/api/v1/my/todo')
        assert res.status_code == 200
        task, = [row for row in res.json() if row['instance_id'] == iid]
        assert task['node_name'] == name and task['can_act'] and task['can_reject_to_applicant']
        return task

    async def decide(task, action, **details):
        return await s.tf_reviewer.post(f"/api/v1/my/todo/{task['node_id']}/act",
            json={'action':action, 'comment':'请核对申请内容', **details})

    first = await current('主管初审')
    original = first['form'][key]
    assert (await decide(first, 'approve')).json()['status'] == 'pending'
    second = await current('业务复核')
    for action in ('approve', 'reject', 'reject_to_applicant'):
        refused = await decide(second, action, field_updates={key:new_value})
        assert refused.status_code == 422, refused.text
    assert (await current('业务复核'))['form'][key] == original
    returned = await decide(second, 'reject_to_applicant')
    assert returned.status_code == 200 and returned.json()['status'] == 'rejected', returned.text
    await check_resubmit_views(s, iid, allowed=True)
    assert (await read_request(s, iid))['form'][key] == original
    if invalid_change:
        denied = await s.tf_worker.post(f'/api/v1/my/requests/{iid}/resubmit', json={'detail':invalid_change})
        assert denied.status_code == 422 and (await read_request(s, iid))['status'] == 'rejected'
    changes = {key:new_value, **(extra or {})}
    retried = await s.tf_worker.post(f'/api/v1/my/requests/{iid}/resubmit', json={'detail':changes})
    assert retried.status_code == 200 and retried.json()['status'] == 'pending', retried.text
    for previous, name, status in ((first, '主管初审', 'pending'), (second, '业务复核', 'approved')):
        task = await current(name)
        assert task['node_id'] != previous['node_id'] and task['form'][key] != original
        assert task['form'][key] == (await read_request(s, iid))['form'][key]
        accepted = await decide(task, 'approve')
        assert accepted.status_code == 200 and accepted.json()['status'] == status, accepted.text
    async with s.factory() as db:
        assert (await db.get(FlowNodeInstance, first['node_id'])).status == 'approved'
        assert (await db.get(FlowNodeInstance, second['node_id'])).status == 'rejected'
    return iid


@visible_salary
async def test_applicant_changes_salary_amount_before_both_steps_run_again(salary_case):
    s = salary_case
    await publish_steps(s, s.salary_template)
    wages = await old_wages(s)
    submitted = await submit_salary(s, {**await basis(s), 'new_amount':'11543.21'})
    iid = await correct_and_review(s, submitted, 'new_amount', '12040.50')
    effect = (await read_request(s, iid))['salary_adjust_effect']
    assert Decimal(str(effect['new_amount'])) == Decimal('12040.50')
    same(await old_wages(s), wages)


async def test_applicant_changes_contract_terms_before_both_steps_run_again(contract_case):
    s = contract_case
    await publish_steps(s, s.contract_template)
    source = await direct_contract(s, s.people[0])
    original = (await contracts(s.tf_worker))[source]
    submitted = await submit_contract(s, use_contract('amend', original, probation_months=2))
    iid = await correct_and_review(s, submitted, 'probation_months', 3)
    effect = (await read_request(s, iid))['contract_effect']
    assert effect['before_terms']['probation_months'] == original['probation_months'] == 1
    assert effect['after_terms']['probation_months'] == (await contracts(s.tf_worker))[source]['probation_months'] == 3


@pytest.mark.parametrize('kind', ['overtime','outing','business_trip','legacy_trip'])
async def test_applicant_corrects_attendance_request_before_both_steps_run_again(training_flow_case, kind):
    from app.services.request_contract import payload_hash

    s = training_flow_case
    business_type = 'business_trip' if kind == 'legacy_trip' else kind
    res = await s.admin.post('/api/v1/flow/templates', json={'business_type':business_type,
        'name':'考勤申请更正核对', 'definition':two_steps(s)})
    assert res.status_code == 201, res.text
    tid = res.json()['id']
    date_key = {'overtime':'ot_date', 'outing':'date', 'business_trip':'start_date'}[business_type]
    original = {date_key:'2026-11-02', 'start_time':'18:00','end_time':'20:00','note':'员工原说明'}
    if business_type == 'overtime':
        original.update(ot_kind='workday', hours='2')
    else:
        original['destination'] = '原定地点'
        if business_type == 'business_trip':
            original.update(time_mode='specified', end_date='2026-11-04')
    try:
        assert (await s.admin.post(f'/api/v1/flow/templates/{tid}/publish', json={})).status_code == 200
        submitted = await s.tf_worker.post('/api/v1/my/requests', json={'request_type':business_type,
            'request_id':str(uuid4()), 'title':'本人考勤申请', 'detail':original})
        assert submitted.status_code == 201, submitted.text
        iid = submitted.json()['instance_id']
        extra = {'note':None}
        invalid = None
        if kind == 'legacy_trip':
            # 在测试库载入升级前只有日期的原申请，再由原员工实际改期。
            async with s.factory() as db:
                inst = await db.get(FlowInstance, iid)
                removed = ('time_mode','start_time','end_time')
                details = {k:v for k,v in original.items() if k not in removed}
                raw = {k:v for k,v in inst.form_snapshot.items() if k not in removed}
                raw['_request'] = {**raw['_request'],'payload_hash':payload_hash(kind='business_trip',
                    title=raw['title'], detail=details, employee_id=s.people[0])}
                inst.form_snapshot = raw
                await db.commit()
            invalid = {'time_mode':'specified','start_time':'09:00','end_time':'18:00'}
        if kind in ('outing', 'business_trip'):
            extra.update(start_time='09:15',end_time='18:30',destination='更正地点')
            if kind == 'business_trip':
                extra['time_mode'] = 'specified'
        await correct_and_review(s, submitted, date_key, '2026-11-03', extra=extra, invalid_change=invalid)
        async with s.factory() as db:
            row, = list(await db.scalars(select(AttendanceSpecial).where(AttendanceSpecial.approval_instance_id == iid)))
            assert str(row.start_date) == '2026-11-03' and row.reason is None
            if kind == 'overtime':
                assert str(row.end_date) == '2026-11-03' and row.hours == 2
                assert (await db.get(OvertimeApprovalEffect, iid)).special_record_id == row.id
            else:
                effect = await db.get(PublicOutingApprovalEffect, iid)
                assert effect.special_record_id == row.id and 'note' not in effect.detail
                if kind == 'legacy_trip':
                    assert all(key not in effect.detail for key in ('time_mode','start_time','end_time'))
                    assert (row.start_minute,row.end_minute) == (0,1440)
                else:
                    assert (row.start_minute,row.end_minute,row.destination) == (555,1110,'更正地点')
                assert str(row.end_date) == ('2026-11-03' if kind == 'outing' else '2026-11-04')
    finally:
        async with s.factory() as db:
            versions = select(FlowTemplateVersion.id).where(FlowTemplateVersion.template_id == tid)
            instances = select(FlowInstance.id).where(FlowInstance.template_version_id.in_(versions))
            special = select(AttendanceSpecial.id).where(AttendanceSpecial.approval_instance_id.in_(instances))
            await db.execute(delete(AttendanceChange).where(AttendanceChange.special_record_id.in_(special)))
            for model in (OvertimeApprovalEffect, PublicOutingApprovalEffect):
                await db.execute(delete(model).where(model.instance_id.in_(instances)))
            await db.execute(delete(AttendanceSpecial).where(AttendanceSpecial.id.in_(special)))
            for model in (FlowActionLog, FlowCC, FlowNodeInstance):
                await db.execute(delete(model).where(model.instance_id.in_(instances)))
            await db.execute(delete(FlowInstance).where(FlowInstance.id.in_(instances)))
            template = await db.get(FlowTemplate, tid)
            template.current_version_id = None
            await db.flush()
            await db.execute(delete(FlowNodeDef).where(FlowNodeDef.version_id.in_(versions)))
            await db.execute(delete(FlowTemplateVersion).where(FlowTemplateVersion.template_id == tid))
            await db.delete(template)
            await db.commit()


async def test_applicant_switches_training_plan_after_two_step_return(training_flow_case):
    from tests.test_training_approval_flow import assert_approved, create, reservations

    s = training_flow_case
    await publish_steps(s, s.tf_template)
    submitted, _ = await create(s)
    iid = await correct_and_review(s, submitted, 'training_plan_id', s.tf_plans[1], extra={'note':None})
    result = await assert_approved(s, iid, s.tf_plans[1])
    history = reservations(result, iid)
    assert sorted((row['plan_id'],row['status']) for row in history) == [
        (s.tf_plans[0], 'released'), (s.tf_plans[1], 'confirmed')]
    assert 'note' not in (await read_request(s,iid))['form']
