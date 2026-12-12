"""服务器隔离库核对已批准病假从试算、人工核定到工资锁定。"""

import asyncio
from calendar import monthrange
from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal
import json

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.approval import ApprovalBusinessEffect, FlowInstance, FlowTemplate, FlowTemplateVersion
from app.models.attendance import LeaveRecord, PunchRecord, ShiftSchedule
from app.models.insurance import EmployeeInsurance, SiPolicy
from app.models.payroll import PayrollDetail, PayrollDetailItem, PayrollTask, SalaryItem, SalaryScheme, TaxLedger
from app.models.payroll_tax_config import PayrollTaxInput
from app.models.sick_leave_pay import SickLeavePayAssessment, SickLeavePayBand, SickLeavePayRule
from app.models.sick_leave_payroll_review import SickLeavePayrollReview
from app.services.rule_versions import digest
from tests.test_insurance_piecework_visibility import role_login
from tests.test_sick_leave_pay_attendance import DAY, _approval
from tests.test_payroll_transactions import accounts, payroll_transactions  # noqa: F401


ROOT = '/api/v1/payroll'
VISIBLE = {'payroll:view_amount': {'payroll': 'visible'}}
REVIEW_GRANTS = ['payroll:read', 'payroll:sick_leave_assess']


def region_rule(policy_code, *, percent='50', previous=None):
    return dict(
        policy_code=policy_code, effective_from='2026-11-01', duration_mode='none',
        bands=[
            dict(service_from_months=0, service_to_months=36, pay_percent='20'),
            dict(service_from_months=36, pay_percent=percent),
        ],
        reason='隔离样本核对三年工龄的支付比例', expected_version_id=previous,
    )


async def extend_payroll_fixture(db, sample, last_month_end):
    scheme = await db.get(SalaryScheme, sample.schemes[0])
    scheme.day_count_mode = 'calendar_days'
    shift_id = await db.scalar(select(ShiftSchedule.shift_id).where(
        ShiftSchedule.employee_id == sample.eid, ShiftSchedule.work_date == DAY,
    ))
    assert shift_id is not None
    november_tax = await db.scalar(select(PayrollTaxInput).where(
        PayrollTaxInput.employee_id == sample.eid, PayrollTaxInput.period == '2026-11',
    ))
    assert november_tax is not None
    december = date(2026, 12, 1)
    for offset in range((last_month_end - december).days + 1):
        day = december + timedelta(days=offset)
        db.add(ShiftSchedule(employee_id=sample.eid, work_date=day, shift_id=shift_id))
        db.add_all([
            PunchRecord(employee_id=sample.eid, work_date=day, punch_type=side, punch_minute=minute,
                source_system='csv', external_id=f'sick-pay-{sample.eid}-{day}-{side}', content_hash='a'*64)
            for side, minute in [('punch_in', 540), ('punch_out', 1080)]
        ])
        if day.day == 1:
            db.add(PayrollTaxInput(employee_id=sample.eid, period=day.strftime('%Y-%m'),
                version=1, policy_id=november_tax.policy_id, created_by=sample.aid,
                reason=november_tax.reason, parameters=deepcopy(november_tax.parameters)))


@pytest_asyncio.fixture
async def sick_payroll(payroll_transactions, request):
    sample = payroll_transactions
    duration_mode, first, last = getattr(request, 'param', ('none', DAY, DAY))
    if first == last:
        row, effect, inst = _approval(1, employee_id=sample.eid)
    else:
        # 一份跨期审批在两天各覆盖四小时净排班。
        row, effect, inst = _approval(1, start='14:00', end='14:00', first=first, last=last,
            employee_id=sample.eid)
    last_month_end = last.replace(day=monthrange(last.year, last.month)[1])
    row.pop('id')
    inst.pop('id')
    template_id = version_id = instance_id = leave_id = policy_code = None
    try:
        async with sample.factory.begin() as db:
            policy_code = await db.scalar(select(SiPolicy.code).join(
                EmployeeInsurance, EmployeeInsurance.policy_id == SiPolicy.id,
            ).where(EmployeeInsurance.employee_id == sample.eid))
            assert policy_code
            if first != last:
                await extend_payroll_fixture(db, sample, last_month_end)
            template = await db.scalar(select(FlowTemplate).where(FlowTemplate.business_type == 'leave'))
            if template is None:
                template = FlowTemplate(business_type='leave', name='合成病假工资凭据', status='published')
                db.add(template)
                await db.flush()
                template_id = template.id
            version = await db.scalar(select(FlowTemplateVersion).where(
                FlowTemplateVersion.template_id == template.id,
            ).order_by(FlowTemplateVersion.version.desc()).limit(1))
            if version is None:
                version = FlowTemplateVersion(template_id=template.id, version=1, published=True,
                    definition={'nodes': [{'id': 'end', 'type': 'end'}]}, variables=[])
                db.add(version)
                await db.flush()
                version_id = version.id
            approved = FlowInstance(**inst, template_version_id=version.id, applicant_id=sample.aid)
            db.add(approved)
            await db.flush()
            instance_id = approved.id
            stored = LeaveRecord(**(row | {'approval_instance_id': instance_id}))
            db.add(stored)
            await db.flush()
            leave_id = stored.id
            db.add(ApprovalBusinessEffect(**(effect | {'instance_id': instance_id, 'leave_record_id': leave_id})))
            db.add(SalaryItem(scheme_id=sample.schemes[0], code='SICKPAY', name='病假工资差额',
                formula='sick_leave_adjustment', item_type='income', allow_negative=True, taxable=True))

        attendance_windows = [(DAY, DAY)]
        rule_payload = region_rule(policy_code)
        if first != last:
            # 11 月已有完整日报，只需重算病假的第一天。
            recalc_from = first if first.month == DAY.month else first.replace(day=1)
            attendance_windows = [(recalc_from, first), (last, last_month_end)]
            rule_payload.update(duration_mode=duration_mode, bands=[
                dict(service_from_months=0, duration_from_days='0', duration_to_days='1', pay_percent='40'),
                dict(service_from_months=0, duration_from_days='1', pay_percent='60'),
            ])
        for start, end in attendance_windows:
            attendance = await sample.a.post('/api/v1/attendance/calculate', json={
                'start_date': str(start), 'end_date': str(end), 'employee_ids': [sample.eid], 'use_schedule': True,
            })
            assert attendance.status_code == 200, attendance.text
        rule = await sample.a.post(f'{ROOT}/sick-leave/rules', json=rule_payload)
        assert rule.status_code == 201, rule.text
        assessment = await sample.a.post(f'{ROOT}/sick-leave/employees/{sample.eid}/assessments', json={
            'effective_from': '2026-11-01', 'service_months': 36,
            'monthly_base': '2175.00' if first == last else '1860.00',
            'source': '隔离样本已核对三年工龄和病假基数', 'reason': '试算核对', 'expected_version_id': None,
        })
        assert assessment.status_code == 201, assessment.text
        sample.sick_rule = rule.json()
        sample.sick_assessment_id = assessment.json()['id']
        sample.sick_policy_code = policy_code
        sample.sick_leave_id = leave_id
        sample.sick_approval_id = instance_id
        sample.sick_approval_hash = effect['payload_hash']
        yield sample
    finally:
        async with sample.factory.begin() as db:
            if policy_code is not None:
                rule_ids = select(SickLeavePayRule.id).where(SickLeavePayRule.policy_code == policy_code)
                await db.execute(delete(SickLeavePayBand).where(SickLeavePayBand.rule_id.in_(rule_ids)))
                await db.execute(delete(SickLeavePayRule).where(SickLeavePayRule.policy_code == policy_code))
            await db.execute(delete(SickLeavePayAssessment).where(SickLeavePayAssessment.employee_id == sample.eid))
            if instance_id is not None:
                await db.execute(delete(ApprovalBusinessEffect).where(ApprovalBusinessEffect.instance_id == instance_id))
            if leave_id is not None:
                await db.execute(delete(LeaveRecord).where(LeaveRecord.id == leave_id))
            if instance_id is not None:
                await db.execute(delete(FlowInstance).where(FlowInstance.id == instance_id))
            if version_id is not None:
                await db.execute(delete(FlowTemplateVersion).where(FlowTemplateVersion.id == version_id))
            if template_id is not None:
                await db.execute(delete(FlowTemplate).where(FlowTemplate.id == template_id))


async def read_statement(client, detail_id):
    response = await client.get(f'{ROOT}/details/{detail_id}')
    assert response.status_code == 200, response.text
    data = response.json()
    assert {'quote_ref', 'days', 'items', 'review', 'result'} <= data['sick_leave'].keys()
    return data


async def calculate_period(sample, period, client=None):
    response = await (client if client is not None else sample.a).post(f'{ROOT}/calculate', json={
        'period': period, 'scheme_id': sample.schemes[0], 'employee_ids': [sample.eid],
    })
    assert response.status_code == 200, response.text
    task_id = response.json()['task_id']
    async with sample.factory() as db:
        detail_id = await db.scalar(select(PayrollDetail.id).where(
            PayrollDetail.task_id == task_id, PayrollDetail.employee_id == sample.eid,
        ))
    assert detail_id is not None
    return task_id, detail_id


async def trial(sample, client=None):
    task_id, detail_id = await calculate_period(sample, '2026-11', client)
    assert task_id == sample.tids[0]
    return detail_id


def review_payload(data, paid, previous=None):
    quote = data['sick_leave']
    day, = quote['days']
    assert day['date'] == str(DAY)
    assert (day['sick_minutes'], day['scheduled_minutes']) == (240, 480)
    assert day['attendance_ref']
    assert quote['quote_ref']
    return dict(quote_ref=quote['quote_ref'], expected_version_id=previous, days=[dict(
        date=day['date'], attendance_ref=day['attendance_ref'], duration_mode='none',
        duration_days=None, duration_ref=None, already_paid=paid,
        paid_ref='核对原工资中基本工资已经计入的病假金额', item_codes=['BASE'],
    )])


async def save_review(client, detail_id, payload, *, version=1):
    response = await client.post(f'{ROOT}/details/{detail_id}/sick-leave-review', json=payload)
    assert response.status_code == 201, response.text
    result = response.json()
    assert result['id'] and result['version'] == version and result['quote_ref'] == payload['quote_ref']
    return result


async def lock(sample, client=None):
    return await (client if client is not None else sample.a).post(f'{ROOT}/tasks/{sample.tids[0]}/lock', json={})


def amounts(data):
    return [(item['code'], Decimal(item['amount'])) for item in data['items']]


async def stored_state(sample, detail_id):
    async with sample.factory() as db:
        detail = await db.get(PayrollDetail, detail_id)
        task = await db.get(PayrollTask, detail.task_id)
        items = (await db.execute(select(PayrollDetailItem.item_code, PayrollDetailItem.amount).where(
            PayrollDetailItem.detail_id == detail_id,
        ).order_by(PayrollDetailItem.item_code))).all()
        ledger = await db.scalar(select(TaxLedger).where(TaxLedger.employee_id == sample.eid))
        reviews = (await db.execute(select(SickLeavePayrollReview.id, SickLeavePayrollReview.version,
            SickLeavePayrollReview.quote_ref, SickLeavePayrollReview.reviewed_days).where(
            SickLeavePayrollReview.detail_id == detail_id,
        ).order_by(SickLeavePayrollReview.version))).all()
        approval = await db.get(FlowInstance, sample.sick_approval_id)
        leave = await db.get(LeaveRecord, sample.sick_leave_id)
        proof = await db.scalar(select(ApprovalBusinessEffect.payload_hash).where(
            ApprovalBusinessEffect.leave_record_id == sample.sick_leave_id,
        ))
        return dict(
            status=(task.status, detail.status),
            wages=(detail.gross_pay, detail.taxable_income, detail.tax, detail.net_pay),
            tax_snapshot=detail.tax_snapshot,
            sick_basis=detail.sick_leave_pay_basis,
            items=items,
            reviews=reviews,
            ledger=(ledger.version, ledger.cumulative_income, ledger.cumulative_tax_paid) if ledger else None,
            evidence=(approval.status, leave.status, leave.approval_instance_id, proof),
        )


@pytest.mark.asyncio
@pytest.mark.parametrize('sick_payroll, duration_mode, periods', [
    pytest.param(
        ('continuous', date(2026, 11, 30), date(2026, 12, 1)), 'continuous', [
            ('2026-11-30', '1', '同一份批准病假在两个月各半天，已核对共一天', 30, '0.60', '18.60', '4', '14.60'),
            ('2026-12-01', '1', '同一份批准病假在两个月各半天，已核对共一天', 31, '0.60', '18.00', '20', '-2.00'),
        ], id='continuous-across-pay-periods',
    ),
    pytest.param(
        ('calendar_year', date(2026, 12, 31), date(2027, 1, 1)), 'calendar_year', [
            ('2026-12-31', '4', '2026 年台账核对：此前三天半，加本日半天', 31, '0.60', '18.00', '4', '14.00'),
            ('2027-01-01', '0.5', '2027 年台账核对：本日半天', 31, '0.40', '12.00', '20', '-8.00'),
        ], id='calendar-year-separate-reviewed-totals',
    ),
], indirect=['sick_payroll'])
async def test_cross_period_sick_pay_uses_each_specialist_review(sick_payroll, duration_mode, periods):
    sample = sick_payroll
    specialist = await role_login(sample, REVIEW_GRANTS, VISIBLE)
    locked_statements = []
    for day, duration, source, divisor, ratio, target, paid, adjustment in periods:
        period = day[:7]
        task_id, detail_id = await calculate_period(sample, period)
        original = await read_statement(specialist, detail_id)
        quote = original['sick_leave']
        assert (quote['status'], quote['review'], quote['result']) == ('pending', None, None)
        line, = quote['days']
        assert (line['date'], line['duration_mode']) == (day, duration_mode)
        assert (line['sick_minutes'], line['scheduled_minutes']) == (240, 480)
        assert quote['quote_ref'] and line['attendance_ref']
        assert dict(amounts(original))['SICKPAY'] == 0
        lock_path = f'{ROOT}/tasks/{task_id}/lock'
        denied = await sample.a.post(lock_path, json={})
        assert denied.status_code == 409, denied.text
        assert denied.json()['code'] == 'PAYROLL_SICK_LEAVE_REVIEW_REQUIRED'

        payload = dict(quote_ref=quote['quote_ref'], expected_version_id=None, days=[dict(
            date=day, attendance_ref=line['attendance_ref'], duration_mode=duration_mode,
            duration_days=duration, duration_ref=source, already_paid=paid,
            paid_ref='按原工资基本工资已计入的金额核对', item_codes=['BASE'],
        )])
        checked = await save_review(specialist, detail_id, payload)
        assert await calculate_period(sample, period) == (task_id, detail_id)
        reviewed = await read_statement(specialist, detail_id)
        result = reviewed['sick_leave']['result']
        assert reviewed['sick_leave']['status'] == 'applied'
        assert tuple(Decimal(result[k]) for k in ('target_pay', 'already_paid', 'adjustment')) == (
            Decimal(target), Decimal(paid), Decimal(adjustment),
        )
        assert dict(amounts(reviewed)) == dict(amounts(original)) | {'SICKPAY': Decimal(adjustment)}
        reply = await sample.a.post(lock_path, json={})
        assert reply.status_code == 200, reply.text
        locked = await read_statement(specialist, detail_id)
        assert locked['status'] == 'locked'
        assert locked['sick_leave']['review']['id'] == checked['id']
        locked_statements.append((detail_id, locked))

        async with sample.factory() as db:
            detail = await db.get(PayrollDetail, detail_id)
            basis = detail.sick_leave_pay_basis['calculation']
        attendance_day, = basis['attendance']['days']
        leave, = attendance_day['leaves']
        assert (leave['leave_record_id'], leave['approval_instance_id'], leave['payload_hash']) == (
            sample.sick_leave_id, sample.sick_approval_id, sample.sick_approval_hash,
        )
        used, = basis['calculation']['days']
        assert (used['sick_day'], used['duration_mode'], used['rule_id']) == (day, duration_mode, sample.sick_rule['id'])
        assert (Decimal(used['duration_days']), used['refs']['duration_ref']) == (Decimal(duration), source)
        assert (Decimal(used['divisor']), Decimal(used['pay_ratio'])) == (Decimal(divisor), Decimal(ratio))

    assert len({record['sick_leave']['review']['id'] for _, record in locked_statements}) == 2
    for detail_id, locked in locked_statements:
        assert await read_statement(specialist, detail_id) == locked


@pytest.mark.asyncio
@pytest.mark.parametrize('already_paid, adjustment', [('10', Decimal('15')), ('30', Decimal('-5'))])
async def test_approved_half_day_only_adds_or_deducts_reviewed_difference_and_locks_once(
    sick_payroll, already_paid, adjustment,
):
    sample = sick_payroll
    detail_id = await trial(sample)
    original = await read_statement(sample.a, detail_id)
    assert original['sick_leave']['status'] == 'pending'
    assert dict(amounts(original)) == {'BASE': Decimal('100000'), 'SIHF': Decimal('600'), 'SICKPAY': Decimal('0')}
    assert original['sick_leave']['review'] is None and original['sick_leave']['result'] is None
    before = await stored_state(sample, detail_id)
    assert before['ledger'] is None
    denied = await lock(sample)
    assert denied.status_code == 409, denied.text
    assert denied.json()['code'] == 'PAYROLL_SICK_LEAVE_REVIEW_REQUIRED'
    assert await stored_state(sample, detail_id) == before

    specialist = await role_login(sample, REVIEW_GRANTS, VISIBLE)
    payload = review_payload(await read_statement(specialist, detail_id), already_paid)
    checked = await save_review(specialist, detail_id, payload)
    waiting = await read_statement(specialist, detail_id)
    assert waiting['sick_leave']['status'] == 'pending' and waiting['sick_leave']['result'] is None
    assert waiting['sick_leave']['review']['id'] == checked['id']
    assert amounts(waiting) == amounts(original)
    assert await trial(sample) == detail_id
    reviewed = await read_statement(specialist, detail_id)
    assert reviewed['sick_leave']['status'] == 'applied'
    result = reviewed['sick_leave']['result']
    assert Decimal(result['target_pay']) == Decimal('25')
    assert Decimal(result['already_paid']) == Decimal(already_paid)
    assert Decimal(result['adjustment']) == adjustment
    assert dict(amounts(reviewed)) == dict(amounts(original)) | {'SICKPAY': adjustment}
    assert Decimal(reviewed['gross_pay']) == Decimal(original['gross_pay']) + adjustment
    expected_tax = Decimal(original['tax']) + adjustment * Decimal('0.10')
    assert Decimal(reviewed['tax']) == expected_tax

    before_retry = await stored_state(sample, detail_id)
    assert before_retry['ledger'] is None
    assert [row.version for row in before_retry['reviews']] == [1]
    basis = before_retry['sick_basis']['calculation']
    line, = basis['calculation']['days']
    assert (line['rule_id'], line['assessment_id'], line['service_months']) == (
        sample.sick_rule['id'], sample.sick_assessment_id, 36,
    )
    assert (Decimal(line['daily_base']), Decimal(line['pay_ratio'])) == (Decimal('100'), Decimal('0.50'))
    day, = basis['attendance']['days']
    approval, = day['leaves']
    assert (approval['leave_record_id'], approval['approval_instance_id'], approval['payload_hash']) == (
        sample.sick_leave_id, sample.sick_approval_id, sample.sick_approval_hash,
    )
    assert await trial(sample) == detail_id
    assert await stored_state(sample, detail_id) == before_retry
    accepted = await lock(sample)
    assert accepted.status_code == 200, accepted.text
    locked = await stored_state(sample, detail_id)
    assert locked['status'] == ('locked', 'locked')
    assert locked['ledger'] == (1, Decimal(reviewed['gross_pay']), expected_tax)
    assert locked['evidence'] == ('approved', 'approved', sample.sick_approval_id, sample.sick_approval_hash)

    replay = await lock(sample, sample.b)
    assert replay.status_code == 200 and replay.json()['idempotent'] is True
    rejected = await specialist.post(f'{ROOT}/details/{detail_id}/sick-leave-review',
        json=payload | {'expected_version_id': checked['id']})
    assert rejected.status_code == 409, rejected.text
    assert rejected.json()['code'] == 'PAYROLL_SICK_LEAVE_REVIEW_CHANGED'
    independent, login = await sample.login(is_admin=True)
    assert login.status_code == 200
    reread = await read_statement(independent, detail_id)
    assert reread['status'] == 'locked'
    assert reread['sick_leave']['review']['id'] == checked['id']
    assert reread['sick_leave']['review']['days'][0]['paid_ref'] == payload['days'][0]['paid_ref']
    assert (reread['gross_pay'], reread['tax'], amounts(reread)) == (
        reviewed['gross_pay'], reviewed['tax'], amounts(reviewed),
    )
    assert await stored_state(sample, detail_id) == locked


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['review', 'region_rule'])
async def test_saved_review_or_changed_rule_requires_new_trial_before_lock(sick_payroll, change):
    sample = sick_payroll
    detail_id = await trial(sample)
    specialist = await role_login(sample, REVIEW_GRANTS, VISIBLE)
    initial = await read_statement(specialist, detail_id)
    review = await save_review(specialist, detail_id, review_payload(initial, '10'))
    assert await trial(sample) == detail_id
    calculated = await read_statement(sample.a, detail_id)
    assert (await stored_state(sample, detail_id))['ledger'] is None

    if change == 'review':
        current = await read_statement(specialist, detail_id)
        corrected = await save_review(specialist, detail_id, review_payload(current, '30', review['id']), version=2)
        assert corrected['id'] != review['id']
    else:
        response = await sample.a.post(f'{ROOT}/sick-leave/rules',
            json=region_rule(sample.sick_policy_code, percent='60', previous=sample.sick_rule['id']))
        assert response.status_code == 201, response.text
        assert response.json()['version'] == 2

    before_lock = await stored_state(sample, detail_id)
    denied = await lock(sample)
    assert denied.status_code == 409, denied.text
    assert denied.json()['code'] == 'PAYROLL_SICK_LEAVE_REVIEW_REQUIRED'
    independent, login = await sample.login(is_admin=True)
    assert login.status_code == 200
    reread = await read_statement(independent, detail_id)
    assert (reread['status'], reread['gross_pay'], reread['tax'], amounts(reread)) == (
        'draft', calculated['gross_pay'], calculated['tax'], amounts(calculated),
    )
    assert await stored_state(sample, detail_id) == before_lock


@pytest.mark.asyncio
async def test_only_sick_leave_assessor_with_full_amount_permission_can_save(sick_payroll):
    sample = sick_payroll
    detail_id = await trial(sample)
    initial = await read_statement(sample.a, detail_id)
    payload = review_payload(initial, '10')
    before = await stored_state(sample, detail_id)
    url = f'{ROOT}/details/{detail_id}/sick-leave-review'

    for permissions, field_policy in ((['payroll:read'], VISIBLE), (REVIEW_GRANTS, {})):
        restricted = await role_login(sample, permissions, field_policy)
        denied = await restricted.post(url, json=payload)
        assert denied.status_code == 403, denied.text
        if not field_policy:
            hidden = await restricted.get(f'{ROOT}/details/{detail_id}')
            assert hidden.status_code == 200 and 'sick_leave' not in hidden.json()
            hidden_batch = await restricted.get(f'{ROOT}/tasks/{sample.tids[0]}/details')
            assert hidden_batch.status_code == 200 and 'sick_leave' not in hidden_batch.json()['items'][0]
    independent, login = await sample.login(is_admin=True)
    assert login.status_code == 200
    assert (await read_statement(independent, detail_id))['sick_leave']['review'] is None
    assert await stored_state(sample, detail_id) == before
    specialist = await role_login(sample, REVIEW_GRANTS, VISIBLE)
    await save_review(specialist, detail_id, payload)


def test_daily_original_pay_claims_do_not_count_the_same_income_twice():
    from app.services.sick_leave_pay import SickLeavePayConfigError
    from app.services.sick_leave_payroll_flow import validate_review

    days = [dict(date=f'2026-11-0{day}', attendance_ref=str(day) * 64, duration_mode='none') for day in range(1, 4)]
    quote = dict(reason=None, days=days,
        original={'items': [{'code': 'BASE', 'amount': '100.00'}, {'code': 'ALLOWANCE', 'amount': '100.00'}]})

    def reviewed(day, codes, amount):
        return dict(day=day['date'], attendance_ref=day['attendance_ref'], duration_mode='none', duration_days=None,
                    duration_ref=None, paid_ref='核对工资明细', already_paid=amount, source_item_codes=codes)

    blocked = [reviewed(days[0], ['BASE'], '80.00'), reviewed(days[1], ['BASE'], '80.00'),
               reviewed(days[2], ['ALLOWANCE'], '0.00')]
    with pytest.raises(SickLeavePayConfigError, match='重复使用了同一笔原工资'):
        validate_review(quote, blocked)

    # The first date can use either item. The second date can only use BASE.
    covered = [reviewed(days[0], ['ALLOWANCE', 'BASE'], '80.00'),
               reviewed(days[1], ['BASE'], '80.00'), reviewed(days[2], ['ALLOWANCE'], '40.00')]
    assert [day.already_paid for day in validate_review(quote, covered)] == [Decimal(80), Decimal(80), Decimal(40)]


@pytest.mark.asyncio
@pytest.mark.parametrize('scenario', [
    'ordered', 'concurrent', 'missing_segments', 'shortened_segments', 'missing_basis', 'zero_difference_missing_basis',
])
async def test_other_locked_payroll_claims_the_same_approved_minutes_only_once(sick_payroll, scenario):
    sample = sick_payroll
    async with sample.factory.begin() as db:
        db.add(SalaryItem(scheme_id=sample.schemes[1], code='SICKPAY', name='病假工资差额',
            formula='sick_leave_adjustment', item_type='income', allow_negative=True, taxable=True))

    async def second_trial():
        reply = await sample.a.post(f'{ROOT}/calculate', json={'period': '2026-11',
            'scheme_id': sample.schemes[1], 'employee_ids': [sample.eid]})
        assert reply.status_code == 200, reply.text
        return reply.json()

    first_detail_id = await trial(sample)
    first_quote = await read_statement(sample.a, first_detail_id)
    original_paid = '25' if scenario == 'zero_difference_missing_basis' else '10'
    first_review = await save_review(sample.a, first_detail_id, review_payload(first_quote, original_paid))
    assert await trial(sample) == first_detail_id
    assert (await second_trial())['sick_leave_pending_count'] == 1
    async with sample.factory() as db:
        second_detail_id = await db.scalar(select(PayrollDetail.id).where(
            PayrollDetail.task_id == sample.tids[1], PayrollDetail.employee_id == sample.eid))
    second_quote = await read_statement(sample.a, second_detail_id)
    await save_review(sample.a, second_detail_id, review_payload(second_quote, '10'))
    await second_trial()
    before = await read_statement(sample.a, second_detail_id)
    assert dict(amounts(before))['SICKPAY'] == 15

    second_path = f'{ROOT}/tasks/{sample.tids[1]}/lock'
    if scenario == 'concurrent':
        replies = await asyncio.gather(lock(sample), sample.b.post(second_path, json={}))
        assert sorted(result.status_code for result in replies) == [200, 409]
        rejected = next(reply for reply in replies if reply.status_code == 409)
        assert rejected.json()['code'] == 'PAYROLL_SICK_LEAVE_REVIEW_REQUIRED'
        winner, loser = ((first_detail_id, second_detail_id) if replies[0].status_code == 200
                         else (second_detail_id, first_detail_id))
        assert (await stored_state(sample, winner))['status'] == ('locked', 'locked')
        remaining = await stored_state(sample, loser)
        assert remaining['status'] == ('calculated', 'draft')
        assert remaining['ledger'][0] == 1
        return

    assert (await lock(sample)).status_code == 200
    first_locked = await read_statement(sample.a, first_detail_id)
    if scenario in ('missing_segments', 'shortened_segments', 'missing_basis', 'zero_difference_missing_basis'):
        async with sample.factory.begin() as db:
            detail = await db.get(PayrollDetail, first_detail_id)
            task = await db.get(PayrollTask, detail.task_id)
            assert json.loads(task.rule_snapshot)['sick_leave_adopted_reviews'] == {str(first_detail_id): first_review['id']}
            if scenario == 'zero_difference_missing_basis':
                assert dict(amounts(first_locked))['SICKPAY'] == 0
            original_basis = deepcopy(detail.sick_leave_pay_basis)
            damaged = deepcopy(original_basis)
            recorded = damaged['calculation']
            attendance = recorded['attendance']
            day, = attendance['days']
            if scenario == 'missing_segments':
                del day['sick_work_segments']
            else:
                day['sick_work_segments'] = [[540, 600]]
                attendance['digest'] = digest({k: v for k, v in attendance.items() if k != 'digest'})
                recorded['digest'] = digest({k: v for k, v in recorded.items() if k != 'digest'})
            detail.sick_leave_pay_basis = None if scenario.endswith('missing_basis') else damaged
        try:
            draft = await stored_state(sample, second_detail_id)
            blocked = await sample.a.post(second_path, json={})
            assert blocked.status_code == 409, blocked.text
            failed_trial = await sample.a.post(f'{ROOT}/calculate', json={'period': '2026-11',
                'scheme_id': sample.schemes[1], 'employee_ids': [sample.eid]})
            assert failed_trial.status_code == 409, failed_trial.text
            assert failed_trial.json()['code'] == 'PAYROLL_SICK_LEAVE_REVIEW_REQUIRED'
            assert '已锁定工资的病假记录无法核对' in failed_trial.json()['message']
            independent, login = await sample.login(is_admin=True)
            assert login.status_code == 200
            assert await read_statement(independent, second_detail_id) == before
            assert await stored_state(sample, second_detail_id) == draft
        finally:
            async with sample.factory.begin() as db:
                detail = await db.get(PayrollDetail, first_detail_id)
                detail.sick_leave_pay_basis = original_basis
        assert await read_statement(sample.a, first_detail_id) == first_locked
        return

    blocked = await sample.a.post(second_path, json={})
    assert blocked.status_code == 409
    assert blocked.json()['code'] == 'PAYROLL_SICK_LEAVE_REVIEW_REQUIRED'
    assert (await read_statement(sample.a, second_detail_id))['status'] == 'draft'

    recalculated = await second_trial()
    assert recalculated['sick_leave_already_accounted_count'] == 1
    readback = await sample.a.get(f'{ROOT}/details/{second_detail_id}')
    assert readback.status_code == 200
    assert 'sick_leave' not in readback.json()
    assert dict(amounts(readback.json()))['SICKPAY'] == 0
    assert (await sample.a.post(second_path, json={})).status_code == 200
    assert await read_statement(sample.a, first_detail_id) == first_locked


@pytest.mark.asyncio
async def test_locked_payroll_leaves_only_the_unpaid_part_of_a_day(sick_payroll, monkeypatch):
    from app.services import sick_leave_payroll_flow as flow
    from app.services.sick_leave_pay_attendance import SickLeaveAttendance, SickLeaveAttendanceDay

    sample = sick_payroll
    detail_id = await trial(sample)
    await save_review(sample.a, detail_id, review_payload(await read_statement(sample.a, detail_id), '10'))
    await trial(sample)
    assert (await lock(sample)).status_code == 200
    before = await stored_state(sample, detail_id)

    # Supply distinct verified coverage for a longer approval and exercise subtraction against a real locked statement.
    attendance = deepcopy(before['sick_basis']['calculation']['attendance'])
    day, = attendance['days']
    day.update(sick_minutes=300, sick_work_segments=[[540, 720], [780, 900]], attendance_ref='new-approval')
    attendance['digest'] = digest({key: value for key, value in attendance.items() if key != 'digest'})
    new_source = SickLeaveAttendance((SickLeaveAttendanceDay(DAY, 480, 300, 'new-approval'),), attendance)

    async def renewed_attendance(*args, **kwargs):
        return new_source

    monkeypatch.setattr(flow, 'load_sick_leave_pay_attendance', renewed_attendance)
    async with sample.factory() as db:
        remaining = await flow.load_unsettled_attendance(db, employee_id=sample.eid,
            start=DAY.replace(day=1), end=DAY.replace(day=30))
    result, = remaining.days
    assert (result.sick_minutes, result.scheduled_minutes) == (60, 480)
    assert result.attendance_ref != 'new-approval'
    day, = remaining.basis['days']
    assert day['sick_work_segments'] == [[840, 900]]
    assert day['earlier_payroll'][0][0] == detail_id
    assert await stored_state(sample, detail_id) == before

    later = DAY.replace(month=12)
    day, = attendance['days']
    day['date'] = later.isoformat()
    new_source = SickLeaveAttendance((SickLeaveAttendanceDay(later, 480, 300, 'new-approval'),), attendance)
    async with sample.factory.begin() as db:
        detail = await db.get(PayrollDetail, detail_id)
        detail.sick_leave_pay_basis = {'status': 'applied'}
    try:
        async with sample.factory() as db:
            different_period = await flow.load_unsettled_attendance(db, employee_id=sample.eid,
                start=later.replace(day=1), end=later.replace(day=31))
        assert different_period == new_source
    finally:
        async with sample.factory.begin() as db:
            detail = await db.get(PayrollDetail, detail_id)
            detail.sick_leave_pay_basis = before['sick_basis']
