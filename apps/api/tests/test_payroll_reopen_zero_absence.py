"""隔离库真实补卡审批、工资重开及封存考勤和个税回归。"""

from copy import deepcopy
from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.approval import (
    ApprovalBusinessEffect, FlowActionLog, FlowCC, FlowInstance, FlowNodeInstance,
    FlowTemplate, FlowTemplateVersion,
)
from app.models.attendance import AttendanceChange, DailyAttendance, MakeupRule, PunchRecord
from app.models.attendance_lock import AttendanceLock, AttendanceLockEvent
from app.models.day_policy import AttendanceDayEvent, AttendanceDayPlan, AttendanceDayVersion
from app.models.hr import SalaryProfile
from app.models.payroll import PayrollDetail, SalaryItem
from app.models.payroll_reopen import PayrollReopenRevision
from app.models.payroll_reopen_trial import PayrollReopenTrial
from app.models.system import User
from app.services.attendance_freshness import snapshot
from app.services.day_policy_rules import DEFAULTS
from app.services.makeup_completion import SOURCE
from app.services.payroll_reopen_tax_projection import PayrollTaxProjectionError
from app.services.payroll_tax_settlement import digest
from tests.rbac_client import patch_user
from tests.test_insurance_piecework_visibility import role_login
from tests.test_makeup_transactions import BASE as DAY_POLICIES, approve
from tests.test_payroll_reopen_relock import (
    TRIAL_GRANTS, VISIBLE, lock_request, read_receipt, register, relock_storage,
    remove_synthetic_history, save_trial,
)
from tests.test_payroll_reopen_tax import _lock
from tests.test_payroll_reopen_tax_projection import draft_from, project, protected_rows
from tests.test_payroll_transactions import accounts, payroll_transactions


PERIOD_DATES = dict(start_date='2026-11-01', end_date='2026-11-30')
DAY = date(2026, 11, 21)
PERIOD_LOCKS = '/api/v1/attendance/settings/period-locks'


@pytest_asyncio.fixture
async def locked_absence(payroll_transactions):
    sample = payroll_transactions
    name = '重开零旷工验收-' + uuid4().hex
    closing = None
    async with sample.factory.begin() as db:
        salary = await db.scalar(select(SalaryProfile).where(SalaryProfile.employee_id == sample.eid))
        salary.monthly_salary = Decimal('21750')
        db.add(SalaryItem(scheme_id=sample.schemes[0], code='ABS', name='旷工税前扣款',
                          formula='hourly_rate * absent_minutes / 60', item_type='deduction',
                          calc_order=10, taxable=True))
        await db.execute(delete(PunchRecord).where(
            PunchRecord.employee_id == sample.eid, PunchRecord.work_date == DAY,
        ))
        template = FlowTemplate(business_type='makeup', name=name, status='published')
        db.add(template)
        await db.flush()
        version = FlowTemplateVersion(template_id=template.id, version=1, variables=[], definition={
            'nodes': [
                {'id': 'review', 'type': 'approval',
                 'approver_rule': {'type': 'specified_user', 'user_ids': [sample.aid]}},
                {'id': 'end', 'type': 'end'},
            ],
            'config': {'auto_pass_same_person': False},
        })
        db.add(version)
        await db.flush()
        template.current_version_id = version.id
        template_id, version_id = template.id, version.id
        db.add(MakeupRule(name=name, scope_type='employee', scope_values=f'[{sample.eid}]',
                          allow_both_punches=True))
    try:
        settings = await sample.a.post(DAY_POLICIES, json=dict(
            DEFAULTS, name=name, scenario='makeup', method='schedule_day', scope_type='employee',
            scope_values=[sample.eid], effective_from=str(DAY), effective_to=str(DAY),
        ))
        assert settings.status_code == 201, settings.text
        policy = settings.json()
        enabled = await sample.a.post(f"{DAY_POLICIES}/{policy['id']}/enabled", json={
            'expected_digest': policy['digest'], 'expected_event_id': policy['event_id'],
        })
        assert enabled.status_code == 200, enabled.text
        await recalculate(sample)

        range_body = dict(start_date=str(DAY), end_date=str(DAY), employee_ids=[sample.eid])
        review = await sample.a.post(PERIOD_LOCKS + '/preview', json=range_body)
        assert review.status_code == 200, review.text
        confirmed = await sample.a.post(PERIOD_LOCKS, json={
            **range_body, 'name': name, 'reason': '原薪资按缺卡旷工核定',
            'preview_token': review.json()['preview_token'],
        })
        assert confirmed.status_code == 201, confirmed.text
        closing = confirmed.json()
        trial = await sample.retrial(0)
        assert trial.status_code == 200, trial.text
        original = await _lock(sample, trial.json()['task_id'])
        yield sample, original, closing
    finally:
        async with sample.factory.begin() as db:
            await remove_synthetic_history(db, sample.eid)
            revisions = select(PayrollReopenRevision.id).join(
                PayrollDetail, PayrollDetail.id == PayrollReopenRevision.original_detail_id,
            ).where(PayrollDetail.employee_id == sample.eid)
            await db.execute(delete(PayrollReopenTrial).where(PayrollReopenTrial.revision_id.in_(revisions)))
            await db.execute(delete(PayrollReopenRevision).where(PayrollReopenRevision.id.in_(revisions)))
            if closing is not None:
                await db.execute(delete(AttendanceLockEvent).where(AttendanceLockEvent.lock_id == closing['id']))
                await db.execute(delete(AttendanceLock).where(AttendanceLock.id == closing['id']))
            instances = select(FlowInstance.id).where(FlowInstance.template_version_id == version_id)
            for model in (FlowActionLog, FlowCC, FlowNodeInstance, ApprovalBusinessEffect):
                await db.execute(delete(model).where(model.instance_id.in_(instances)))
            await db.execute(delete(FlowInstance).where(FlowInstance.template_version_id == version_id))
            template = await db.get(FlowTemplate, template_id)
            template.current_version_id = None
            await db.flush()
            await db.execute(delete(FlowTemplateVersion).where(FlowTemplateVersion.id == version_id))
            await db.delete(template)
            await db.execute(delete(AttendanceChange).where(AttendanceChange.employee_id == sample.eid))
            plan_ids = (await db.scalars(select(AttendanceDayVersion.plan_id).where(
                AttendanceDayVersion.snapshot['name'].as_string() == name,
            ))).all()
            versions = select(AttendanceDayVersion.id).where(AttendanceDayVersion.plan_id.in_(plan_ids))
            await db.execute(delete(AttendanceDayEvent).where(AttendanceDayEvent.version_id.in_(versions)))
            await db.execute(delete(AttendanceDayVersion).where(AttendanceDayVersion.plan_id.in_(plan_ids)))
            await db.execute(delete(AttendanceDayPlan).where(AttendanceDayPlan.id.in_(plan_ids)))
            await db.execute(delete(MakeupRule).where(
                MakeupRule.name == name, MakeupRule.scope_values == f'[{sample.eid}]',
            ))
            user = await db.get(User, sample.uid)
            if user.employee_id == sample.eid:
                user.employee_id = None


async def recalculate(sample):
    response = await sample.a.post('/api/v1/attendance/calculate', json={**PERIOD_DATES, 'employee_ids': [sample.eid]})
    assert response.status_code == 200, response.text


async def approved_makeup(sample):
    linked = await patch_user(sample.a, sample.uid, {'employee_id': sample.eid})
    assert linked.status_code == 200, linked.text
    employee = await role_login(sample, ['portal:access'], {})
    request = await employee.post('/api/v1/my/requests', json={
        'request_type': 'makeup', 'title': '补齐原旷工日的上下班打卡', 'request_id': str(uuid4()),
        'detail': {'work_date': str(DAY), 'date': str(DAY), 'time': '09:00', 'punch_type': 'punch_in',
                   'out_date': str(DAY), 'out_time': '18:00'},
    })
    assert request.status_code == 201 and request.json()['status'] == 'pending', request.text
    instance_id = request.json()['instance_id']
    async with sample.factory() as db:
        node_id = await db.scalar(select(FlowNodeInstance.id).where(FlowNodeInstance.instance_id == instance_id))
        assert node_id is not None
    accepted = await approve(sample.a, node_id)
    assert accepted.status_code == 200, accepted.text
    async with sample.factory() as db:
        instance = await db.get(FlowInstance, instance_id)
        assert instance.status == 'approved'
        cards = (await db.scalars(select(PunchRecord).where(
            PunchRecord.employee_id == sample.eid, PunchRecord.work_date == DAY, PunchRecord.source_system == SOURCE,
        ))).all()
        assert {row.id for row in cards} == set(instance.form_snapshot['_makeup_result'].values())
        assert {(row.punch_type, row.punch_minute) for row in cards} == {('punch_in', 540), ('punch_out', 1080)}


@pytest.mark.asyncio
async def test_approved_makeup_clears_reopened_absence_but_keeps_original_payroll_and_tax(locked_absence):
    sample, original, closing = locked_absence
    task_id = original.task_id
    wage_url = f'/api/v1/payroll/details/{original.id}'
    assert original.absence_payroll_basis['absent_minutes'] == 480
    assert Decimal(original.tax_snapshot['absence_wage_adjustment']['amount']) == 1000
    assert (original.gross_pay, original.taxable_income, original.tax, original.net_pay) == (
        21750, 20750, Decimal('454.50'), Decimal('19695.50'),
    )
    before = await protected_rows(sample)
    old_view = await sample.b.get(wage_url)
    assert old_view.status_code == 200, old_view.text
    async with sample.factory() as db:
        event_basis = deepcopy((await db.get(AttendanceLockEvent, closing['event_id'])).closing_basis)

    unlocked = await sample.a.post(f"{PERIOD_LOCKS}/{closing['id']}/unlock", json={
        'expected_event_id': closing['event_id'], 'reason': '收到实际出勤资料，准予申请补卡',
    })
    assert unlocked.status_code == 200, unlocked.text
    base = f'/api/v1/payroll/tasks/{task_id}/reopen'
    entry = await register(sample.a, base, sample.eid, 'reopen-confirmed-absence')
    trial_url = f'{base}/revisions/{entry["id"]}/trial'
    pending = await relock_storage(sample, task_id)
    denied = await sample.a.post(trial_url, json={'employee_id': sample.eid})
    assert denied.status_code == 409, denied.text
    reader, login = await sample.login(is_admin=True)
    assert login.status_code == 200 and reader.cookies['session_id'] != sample.a.cookies['session_id']
    assert (await reader.get(wage_url)).json() == old_view.json()
    empty = await reader.get(trial_url + '/saved', params={'employee_id': sample.eid})
    assert empty.status_code == 200 and empty.json() is None
    assert await protected_rows(sample) == before
    assert await relock_storage(sample, task_id) == pending

    await approved_makeup(sample)
    await recalculate(sample)
    async with sample.factory() as db:
        row = (await db.execute(select(DailyAttendance).where(
            DailyAttendance.employee_id == sample.eid, DailyAttendance.work_date == DAY,
        ))).scalar_one()
        assert row.actual_minutes == 480 and not row.is_absent and not row.is_missing_punch
        corrected = await snapshot(db, sample.eid, date(2026, 11, 1), date(2026, 11, 30))
        assert corrected['days'] == 30 and 'closing_attendance' not in corrected
        assert corrected['digest'] != original.attendance_snapshot['digest']

    forged = draft_from(original, original)
    forged.attendance_snapshot = {**corrected, 'digest': '0' * 64}
    forged.absence_payroll_basis = None
    forged.tax_snapshot.pop('absence_wage_adjustment')
    forged.taxable_income = original.gross_pay
    with pytest.raises(PayrollTaxProjectionError):
        await project(sample, original, forged)
    assert await protected_rows(sample) == before

    writer = await role_login(sample, [*TRIAL_GRANTS, 'payroll:lock'], VISIBLE)
    saved = await save_trial(writer, trial_url, sample.eid, 'save-zero-absence')
    assert Decimal(saved['proposed']['gross_pay']) == 21750
    assert Decimal(saved['proposed']['tax']) == Decimal('484.50')
    assert Decimal(saved['proposed']['net_pay']) == Decimal('20665.50')
    assert Decimal(saved['net_difference']) == 970
    assert await protected_rows(sample) == before

    lock_url = trial_url + '/lock'
    payload = lock_request(saved, 'lock-zero-absence')
    locked = await writer.post(lock_url, json=payload)
    assert locked.status_code == 200, locked.text
    receipt = locked.json()
    new_id = receipt['replacement_detail_id']
    reader, login = await sample.login(is_admin=True)
    assert login.status_code == 200 and reader.cookies['session_id'] != writer.cookies['session_id']
    assert await read_receipt(reader, lock_url, sample.eid) == receipt
    assert (await reader.get(wage_url)).json() == old_view.json()
    task_view = await reader.get(f'/api/v1/payroll/tasks/{task_id}/details')
    assert task_view.status_code == 200, task_view.text
    [shown] = task_view.json()['items']
    assert (shown['id'], shown['status'], Decimal(shown['net_pay'])) == (new_id, 'locked', Decimal('20665.50'))

    after = await protected_rows(sample)
    assert after[0] == before[0]
    assert [row for row in after[1] if row.id != new_id] == before[1]
    assert [row for row in after[2] if row.detail_id != new_id] == before[2]
    [new] = [row for row in after[1] if row.id == new_id]
    assert new.original_detail_id == original.id and new.attendance_snapshot == corrected
    assert new.absence_payroll_basis is None and 'absence_wage_adjustment' not in new.tax_snapshot
    assert new.taxable_income == 21750 and new.tax == Decimal('484.50')
    assert new.tax_snapshot['input_id'] == original.tax_snapshot['input_id']
    assert new.tax_snapshot['policy_digest'] == original.tax_snapshot['policy_digest']
    [old_ledger], [ledger] = before[3], after[3]
    assert (ledger.cumulative_income, ledger.cumulative_tax_paid, ledger.version) == (
        21750, Decimal('484.50'), old_ledger.version + 1,
    )
    posted = await relock_storage(sample, task_id)
    [generation] = posted['generations']
    [month] = generation.snapshot['entries']
    assert (month['anchor_detail_id'], month['effective_detail_id']) == (original.id, new_id)
    assert month['source_ref'] == digest(new.tax_snapshot)
    retry = await writer.post(lock_url, json=payload)
    assert retry.status_code == 200 and retry.json() == receipt
    assert await protected_rows(sample) == after
    assert await relock_storage(sample, task_id) == posted
    async with sample.factory() as db:
        kept = await db.get(AttendanceLockEvent, closing['event_id'])
        assert kept.action == 'locked' and kept.closing_basis == event_basis
