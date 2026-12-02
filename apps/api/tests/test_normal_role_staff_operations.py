"""员工自助、培训管理、社保及工资调整的正常办理。"""
from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy import delete, select

from app.models.payroll import PayrollAdjustment, PayrollDetail
from tests import test_attendance_cancellation_waiting_access as cancellations
from tests import test_portal_remaining_waiting_sessions as portal
from tests import test_training_insurance_unique_waiting_access as catalog
from tests import test_training_publish_insurance_waiting_access as insurance
from tests.test_attendance_cancellation_waiting_access import (
    accounts, cancellation_writer, concurrent_requests, makeup_transaction, overtime_transactions,
    public_outing_transactions,
)
from tests.test_insurance_piecework_visibility import role_login
from tests.test_normal_role_business_actions import confirm_actor, record
from tests.test_payroll_transactions import payroll_transactions
from tests.test_portal_remaining_waiting_sessions import portal_remaining_writer
from tests.test_training_publish_insurance_waiting_access import publish_insurance_writer
from tests.test_training_write_access import training_writer


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', ['urge', 'resubmit', 'self_enroll', 'exam_submit'])
async def test_employee_handles_own_requests_and_training(portal_remaining_writer, operation):
    s = portal_remaining_writer
    path, payload = await portal.prepare_operation(s, operation)
    scope = await confirm_actor(s.p4_worker)
    before = await portal.source_state(s)
    result = await s.p4_worker.post(path, json=payload)
    assert 200 <= result.status_code < 300, result.text
    portal.normal_changes(s, operation, result, before, await portal.source_state(s))
    record(operation, result, scope)


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', ['makeup','overtime','outing'])
async def test_attendance_admin_cancels_approved_source(cancellation_writer, operation):
    s = cancellation_writer
    instance, entry, _, _ = await cancellations.approved_source(s, operation)
    paths = {'makeup':f'punch-records/{entry}/revoke-makeup','overtime':f'overtime-records/{entry}/cancel',
             'outing':f'public-outing-records/{entry}/cancel'}
    actor = s.cancellation_worker
    scope = await confirm_actor(actor)
    before = await cancellations.snapshot(s)
    result = await actor.post('/api/v1/attendance/'+paths[operation], json={'reason':cancellations.REASON})
    assert result.status_code == 200 and result.json()['idempotent'] is False
    cancellations.assert_normal(s, operation, entry, instance, before, await cancellations.snapshot(s))
    record('cancel_'+operation, result, scope)


@pytest.mark.asyncio
async def test_training_admin_edits_publishes_and_records(training_writer):
    s = training_writer
    actor = s.worker
    scope = await confirm_actor(actor)
    code = 'ROLE-'+uuid4().hex[:14]
    try:
        create = await actor.post('/api/v1/training/courses', json={'code':code,'name':'演示岗前培训'})
        assert create.status_code == 201, create.text
        course = create.json()['course_id']
        record('create_course', create, scope)
        update = await actor.put(f'/api/v1/training/courses/{course}',json={'name':'演示岗位培训'})
        assert update.status_code == 200, update.text
        record('update_course', update, scope)
        publish = await actor.post(f'/api/v1/training/courses/{course}/publish',json={})
        assert publish.status_code == 200, publish.text
        rows, _ = await catalog.unique_rows(s,'course_create',code)
        assert len(rows)==1 and rows[0]['status']=='published' and rows[0]['name']=='演示岗位培训'
        record('publish_course', publish, scope)
        plan = await actor.put(f'/api/v1/training/plans/{s.plan}',json={'title':'演示报名安排'})
        assert plan.status_code == 200, plan.text
        record('edit_training_plan', plan, scope)
        enrolled = await actor.post(f'/api/v1/training/plans/{s.plan}/enroll',params={'employee_id':s.people[1]},json={})
        assert enrolled.status_code == 201, enrolled.text
        record('enroll_employee', enrolled, scope)
        result = await actor.post(f'/api/v1/training/enrollments/{s.entry}/record',
                                  params={'status':'completed', 'score':89},json={})
        assert result.status_code == 200, result.text
        from tests.test_training_write_access import snapshot
        assert any(e[0]==s.entry and e[2]=='completed' and e[3]==89 for e in await snapshot(s))
        record('record_training_result', result, scope)
    finally:
        async with s.factory() as db:
            await db.execute(delete(catalog.TrainingCourse).where(catalog.TrainingCourse.code==code))
            await db.commit()


@pytest.mark.asyncio
async def test_insurance_admin_adds_policy_checks_month_and_ends_enrollment(publish_insurance_writer):
    s = publish_insurance_writer
    actor = await insurance.insurance_operator(s)
    scope = await confirm_actor(actor)
    code = 'ROLE-'+uuid4().hex[:14]
    try:
        rates = [{'kind':k,'employee_rate':'.01','employer_rate':'.02','base_floor':'1000','base_ceiling':'30000'}
                 for k in catalog.REQUIRED_KINDS]
        result = await actor.post('/api/v1/insurance/policies',json={
            'policy':{'code':code,'name':'演示缴费政策','effective_from':'2026-01-01'},'rates':rates})
        assert result.status_code == 201, result.text
        rows, saved_rates = await catalog.unique_rows(s,'policy_create',code)
        assert rows[0]['id']==result.json()['policy_id'] and {v['kind'] for v in saved_rates}==set(catalog.REQUIRED_KINDS)
        record('create_insurance_policy', result, scope)
        before = await insurance.original_state(s)
        preview = await actor.post('/api/v1/insurance/preview',params={'period':'2026-12'})
        assert preview.status_code == 200, preview.text
        assert before['employee_insurance']['employee_id'] in {r['employee_id'] for r in preview.json()}
        assert await insurance.original_state(s)==before
        record('preview_insurance_month', preview, scope)
        closed = await actor.post(f'/api/v1/insurance/enrollments/{s.insurance_enrollment}/close',
                                  params={'effective_to':'2026-12-31'},json={})
        assert closed.status_code == 200 and not closed.json()['idempotent']
        assert (await insurance.original_state(s))['employee_insurance']['effective_to']==date(2026,12,31)
        record('close_insurance_enrollment', closed, scope)
    finally:
        async with s.factory() as db:
            await db.execute(delete(catalog.SiPolicyRate).where(catalog.SiPolicyRate.policy_id.in_(
                select(catalog.SiPolicy.id).where(catalog.SiPolicy.code==code))))
            await db.execute(delete(catalog.SiPolicy).where(catalog.SiPolicy.code==code))
            await db.commit()


@pytest.mark.asyncio
async def test_payroll_specialist_locks_and_adjusts_preserving_original(payroll_transactions):
    s=payroll_transactions
    visible={'payroll:view_amount':{'payroll':'visible'}}
    actor=await role_login(s,['payroll:read','payroll:lock','payroll:adjust'],visible)
    scope=await confirm_actor(actor)
    reply=await actor.post(f'/api/v1/payroll/tasks/{s.tids[0]}/lock',json={})
    assert reply.status_code==200,reply.text
    record('lock_test_wages',reply,scope)
    async with s.factory() as db:
        original=await db.scalar(select(PayrollDetail).where(PayrollDetail.task_id==s.tids[0]))
        did=original.id
        money=original.gross_pay,original.net_pay,original.tax,original.tax_snapshot
    try:
        adjusted=await actor.post(f'/api/v1/payroll/details/{did}/adjustments',json={
            'adjust_type':'supplement','amount':'10.00','reason':'核对演示工资差额'})
        assert adjusted.status_code==201,adjusted.text
        async with s.factory() as db:
            entry=await db.scalar(select(PayrollAdjustment).where(PayrollAdjustment.detail_id==did))
            detail=await db.get(PayrollDetail,did)
            assert entry and detail.status=='adjusted' and (detail.gross_pay,detail.net_pay,detail.tax,detail.tax_snapshot)==money
        record('adjust_locked_wages',adjusted,scope)
    finally:
        async with s.factory() as db:
            await db.execute(delete(PayrollAdjustment).where(PayrollAdjustment.detail_id==did))
            await db.commit()
