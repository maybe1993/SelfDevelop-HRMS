"""用真实薪资专员检查方案标准工时、加班试算及锁定依据。"""
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models.attendance import PunchRecord
from app.models.payroll import SalaryScheme, TaxLedger
from tests.rbac_client import patch_user
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_insurance_piecework_visibility import role_login
from tests.test_monthly_salary_rate_segments_flow import (  # noqa: F401
    day, rates_case, rates_rehire_case, recalculate_attendance, save_salary,
)
from tests.test_payroll_attendance_period_flow import amounts
from tests.test_payroll_transactions import payroll_transactions, read_state  # noqa: F401

ROOT = '/api/v1/payroll'
SCHEMES = f'{ROOT}/schemes'
PERIOD = '2026-11'
WRITE = ['payroll:read', 'payroll:write']
CALCULATE = [*WRITE, 'payroll:calculate', 'payroll:lock']
VISIBLE = {'payroll:view_amount': {'payroll': 'visible'}}


def scheme_form(**overrides):
    return dict(code=f'HOURS-{uuid4().hex[:12]}', name='合成每日标准工时核对',
        effective_from='2026-11-01', **overrides)


def checked(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


async def specialist(s, permissions=WRITE, visibility=VISIBLE):
    client = await role_login(s, permissions, visibility)
    me = checked(await client.get('/api/v1/auth/me'))
    assert me['user_id'] == s.uid and not me['is_super']
    assert set(me['permissions']) == set(permissions) and me['field_visibility'] == visibility
    assert client.cookies['session_id'] != s.b.cookies['session_id']
    return client


async def create_scheme(s, client, form):
    response = await client.post(SCHEMES, json=form)
    if response.status_code == 201:
        s.schemes.append(response.json()['id'])
    return response


async def schemes_with_code(client, code):
    return [row for row in checked(await client.get(SCHEMES)) if row['code'] == code]


async def assert_no_scheme(s, code):
    assert await schemes_with_code(s.b, code) == []
    async with s.factory() as db:
        assert await db.scalar(select(SalaryScheme.id).where(SalaryScheme.code == code)) is None


@pytest.mark.asyncio
@pytest.mark.parametrize('fields, expected', [
    pytest.param({}, '8.00', id='default'),
    pytest.param({'daily_work_hours': '7.50'}, '7.50', id='decimal-string'),
    pytest.param({'daily_work_hours': 7.5}, '7.50', id='number'),
    pytest.param({'daily_work_hours': '0.01'}, '0.01', id='minimum-precision'),
    pytest.param({'daily_work_hours': 24}, '24.00', id='maximum'),
])
async def test_salary_specialist_creates_scheme_and_reads_back_standard_daily_hours(payroll_transactions, fields, expected):
    s = payroll_transactions
    worker = await specialist(s)
    form = scheme_form(**fields)
    created = checked(await create_scheme(s, worker, form), 201)
    assert created['status'] == 'draft' and created['daily_work_hours'] == expected
    own, = await schemes_with_code(worker, form['code'])
    independent, = await schemes_with_code(s.b, form['code'])
    assert independent == own and own['id'] == created['id']
    assert independent['daily_work_hours'] == expected
    async with s.factory() as db:
        stored = await db.get(SalaryScheme, created['id'])
        assert stored.daily_work_hours == Decimal(expected)


@pytest.mark.asyncio
@pytest.mark.parametrize('value', [0, '-0.01', '24.01', '7.501', 7.501, 'abc'],
    ids=['zero', 'negative', 'over-day', 'string-scale', 'numeric-scale', 'invalid-text'])
async def test_invalid_standard_daily_hours_return_422_and_save_nothing(payroll_transactions, value):
    s = payroll_transactions
    worker = await specialist(s)
    form = scheme_form(daily_work_hours=value)
    before = await read_state(s)
    checked(await create_scheme(s, worker, form), 422)
    await assert_no_scheme(s, form['code'])
    assert await read_state(s) == before


@pytest.mark.asyncio
@pytest.mark.parametrize('permissions, visibility', [
    pytest.param(['payroll:read'], VISIBLE, id='missing-write'),
    pytest.param(WRITE, {}, id='amount-hidden'),
])
async def test_standard_daily_hours_creation_requires_scheme_write_and_amount_access(payroll_transactions, permissions, visibility):
    s = payroll_transactions
    denied = await specialist(s, permissions, visibility)
    form = scheme_form(daily_work_hours='7.50')
    before = await read_state(s)
    checked(await create_scheme(s, denied, form), 403)
    await assert_no_scheme(s, form['code'])
    assert await read_state(s) == before


async def publish_scheme(s, worker, **fields):
    created = checked(await create_scheme(s, worker, scheme_form(**fields)), 201)
    path = f'{SCHEMES}/{created["id"]}'
    for code, name, formula, kind in (
        ('BASE', '合成月薪', 'base_salary', 'income'),
        ('HOURS', '每日标准工时核对', 'daily_work_hours', 'statistical'),
        ('HOURLY', '时薪核对', 'hourly_rate', 'statistical'),
        ('WORK_OT', '工作日加班费', 'workday_ot_pay', 'income'),
        ('SIHF', '个人缴费', 'si_employee + hf_employee', 'deduction'),
    ):
        checked(await worker.post(path + '/items', json=dict(code=code, name=name, formula=formula, item_type=kind)), 201)
    checked(await worker.post(path + '/publish', json={}))
    return created['id']


async def calculate(s, worker, scheme_id):
    result = checked(await worker.post(f'{ROOT}/calculate', json=dict(
        period=PERIOD, scheme_id=scheme_id, employee_ids=[s.eid])))
    assert result['employee_count'] == 1
    task_id = result['task_id']
    if task_id not in s.tids:
        s.tids.append(task_id)
    return task_id


async def wage_view(s, task_id):
    row, = checked(await s.b.get(f'{ROOT}/tasks/{task_id}/details'))['items']
    return checked(await s.b.get(f'{ROOT}/details/{row["id"]}'))


@pytest.mark.asyncio
async def test_actual_overtime_uses_the_selected_scheme_hours_and_legacy_default(rates_case):
    s = rates_case
    worker = await specialist(s, CALCULATE)
    await save_salary(s, 1, '13050')
    # 夹具在 2 日、16 日各有 60 分钟工作日加班。日薪 13050 ÷ 21.75 = 600 元。
    for fields, hours, hourly, overtime in (({}, '8.00', '75.00', '225.00'),
            ({'daily_work_hours': '7.50'}, '7.50', '80.00', '240.00')):
        scheme_id = await publish_scheme(s, worker, **fields)
        task_id = await calculate(s, worker, scheme_id)
        actual = await wage_view(s, task_id)
        lines = {row['code']: Decimal(row['amount']) for row in actual['items']}
        assert lines['HOURS'] == Decimal(hours) and lines['HOURLY'] == Decimal(hourly)
        assert lines['BASE'] == Decimal('13050') and lines['WORK_OT'] == Decimal(overtime)
        assert Decimal(actual['gross_pay']) == Decimal('13050') + Decimal(overtime)
        basis = (await amounts(s, task_id))['rates']
        assert [(row['day'], row['effective_minutes']) for row in basis['overtime_days']] == [
            ('2026-11-02', 60), ('2026-11-16', 60)]
        if fields:
            assert basis['day_count_basis']['daily_work_hours'] == '7.50'
        else:
            assert 'daily_work_hours' not in basis['day_count_basis']


@pytest.mark.asyncio
async def test_changed_scheme_hours_require_a_new_trial_and_preserve_payroll(rates_case):
    s = rates_case
    worker = await specialist(s, CALCULATE)
    await save_salary(s, 1, '13050')
    old_task = await calculate(s, worker, await publish_scheme(s, worker))
    locked = checked(await worker.post(f'{ROOT}/tasks/{old_task}/lock', json={}))
    assert locked['status'] == 'locked'
    old_wage = await wage_view(s, old_task)
    old_statement = await amounts(s, old_task)
    assert old_wage['status'] == 'locked' and old_statement['lines']['WORK_OT'] == Decimal('225.00')

    scheme_id = await publish_scheme(s, worker, daily_work_hours='7.50')
    task_id = await calculate(s, worker, scheme_id)
    draft = await wage_view(s, task_id)
    original = await amounts(s, task_id)
    protected = await read_state(s)
    assert draft['status'] == 'draft' and original['lines']['WORK_OT'] == Decimal('240.00')
    assert original['rates']['day_count_basis']['daily_work_hours'] == '7.50'
    # 现有已发布方案没有原位编辑入口。仅在隔离库更改这一方案字段，模拟试算依据过期。
    async with s.factory.begin() as db:
        scheme = await db.get(SalaryScheme, scheme_id)
        code = scheme.code
        scheme.daily_work_hours = Decimal('6.00')
    updated, = await schemes_with_code(s.b, code)
    assert updated['daily_work_hours'] == '6.00'

    stale_view = await wage_view(s, task_id)
    assert stale_view['attendance_needs_refresh'] is True and '每日标准工时' in stale_view['attendance_message']
    assert stale_view == dict(draft, attendance_needs_refresh=True, attendance_message=stale_view['attendance_message'])

    refused = checked(await worker.post(f'{ROOT}/tasks/{task_id}/lock', json={}), 409)
    assert '每日标准工时' in refused['message'] and '重新试算' in refused['message']
    assert await wage_view(s, task_id) == stale_view and await amounts(s, task_id) == original
    assert await wage_view(s, old_task) == old_wage and await amounts(s, old_task) == old_statement
    assert await read_state(s) == protected

    assert await calculate(s, worker, scheme_id) == task_id
    renewed = await amounts(s, task_id)
    assert renewed['lines']['HOURLY'] == Decimal('100.00') and renewed['lines']['WORK_OT'] == Decimal('300.00')
    assert renewed['rates']['day_count_basis']['daily_work_hours'] == '6.00'
    assert (await wage_view(s, task_id))['attendance_needs_refresh'] is False
    assert await wage_view(s, old_task) == old_wage and await amounts(s, old_task) == old_statement


@pytest.mark.asyncio
async def test_midmonth_raise_pays_each_overtime_day_at_its_own_seven_and_half_hour_rate(rates_case):
    s = rates_case
    worker = await specialist(s, CALCULATE)
    await save_salary(s, 1, '13050')
    await save_salary(s, 16, '26100')
    scheme_id = await publish_scheme(s, worker, daily_work_hours='7.50')

    # 两个工资标准的时薪分别为 13050 ÷ 21.75 ÷ 7.5 = 80 和 160。
    # 分别保留一天加班核对实际金额，恢复两天后按同一个任务重新试算再锁定。
    task_id = None
    for overtime_days, amount in (((2,), '120.00'), ((16,), '240.00'), ((2, 16), '360.00')):
        async with s.factory.begin() as db:
            for number in (2, 16):
                punch = await db.scalar(select(PunchRecord).where(PunchRecord.employee_id == s.eid,
                    PunchRecord.work_date == day(number), PunchRecord.punch_type == 'punch_out'))
                assert punch is not None
                punch.punch_minute = 1140 if number in overtime_days else 1080
        await recalculate_attendance(s)
        current = await calculate(s, worker, scheme_id)
        if task_id is None:
            task_id = current
        assert current == task_id
        draft = await amounts(s, task_id)
        basis = draft['rates']
        assert basis['day_count_basis']['daily_work_hours'] == '7.50'
        assert [(row['day'], row['effective_minutes']) for row in basis['overtime_days']] == [
            (str(day(number)), 60) for number in overtime_days]
        assert [(row['start'], Decimal(row['reference']), row['workday_ot']) for row in basis['segments']] == [
            (str(day(1)), Decimal('13050'), 60 if 2 in overtime_days else 0),
            (str(day(16)), Decimal('26100'), 60 if 16 in overtime_days else 0),
        ]
        # 五个排班工作日按调薪前两日、调薪后三日加权。工作日加班按 1.5 倍支付。
        assert draft['lines']['BASE'] == Decimal('20880.00')
        assert draft['lines']['WORK_OT'] == Decimal(amount)
        assert draft['gross'] == Decimal('20880.00') + Decimal(amount)

    result = checked(await worker.post(f'{ROOT}/tasks/{task_id}/lock', json={}))
    assert result['status'] == 'locked' and result['idempotent'] is False
    locked = await wage_view(s, task_id)
    assert locked['status'] == 'locked' and Decimal(locked['gross_pay']) == Decimal('21240.00')
    lines = {row['code']: Decimal(row['amount']) for row in locked['items']}
    assert lines['WORK_OT'] == Decimal('360.00')
    assert (await amounts(s, task_id))['rates'] == basis


@pytest.mark.asyncio
async def test_same_month_rehire_with_seven_and_half_hour_scheme_has_one_payslip_and_tax_entry(rates_rehire_case):
    s = rates_rehire_case
    worker = await specialist(s, [*CALCULATE, 'payroll:issue_payslip'])
    scheme_id = await publish_scheme(s, worker, daily_work_hours='7.50')
    task_id = await calculate(s, worker, scheme_id)
    path = f'{ROOT}/tasks/{task_id}'
    draft = await amounts(s, task_id)
    basis = draft['rates']
    assert basis['day_count_basis']['daily_work_hours'] == '7.50'
    assert [(row['day'], row['effective_minutes']) for row in basis['overtime_days']] == [
        (str(day(2)), 60), (str(day(16)), 60)]
    terms = basis['employment_terms']
    # 原任期月薪 13050 × 20/30，返聘月薪 26100 × 15/30。两天加班各按发生日时薪的 1.5 倍。
    assert [(row['start'], row['end'], row['gross_base'], row['overtime_pay']) for row in terms] == [
        (str(day(1)), str(day(20)), '8700.00', '120.00'),
        (str(day(16)), str(day(30)), '13050.00', '240.00'),
    ]
    assert draft['lines']['BASE'] == Decimal('21750.00') and draft['lines']['WORK_OT'] == Decimal('360.00')
    assert draft['lines']['SIHF'] == Decimal('600.00')
    assert draft['gross'] == Decimal('22110.00')
    # 两段任职在同一个纳税月，只减除一次5000元。个税为（22110 - 600 - 5000）× 3%。
    assert draft['tax_basis']['employment']['months'] == 1
    assert draft['tax'] == Decimal('495.30') and draft['net'] == Decimal('21014.70')
    assert (await read_state(s))['ledger'] is None

    first = checked(await worker.post(path + '/lock', json={}))
    assert first['status'] == 'locked' and first['idempotent'] is False
    posted = await amounts(s, task_id)
    assert posted == dict(draft, status='locked')
    async with s.factory() as db:
        ledger, = (await db.scalars(select(TaxLedger).where(TaxLedger.employee_id == s.eid))).all()
        assert (ledger.tax_year, ledger.months_paid, ledger.version) == (2026, 11, 1)
        assert ledger.cumulative_income == Decimal('22110.00')
        assert ledger.cumulative_special_deduction == Decimal('600.00')
        assert ledger.cumulative_tax_paid == Decimal('495.30')
    locked_state = await read_state(s)
    repeated = checked(await worker.post(path + '/lock', json={}))
    assert repeated['idempotent'] is True and await read_state(s) == locked_state

    issue = checked(await worker.post(path + '/issue-payslips', json={}))
    assert issue['issued'] == 1
    repeated_issue = checked(await worker.post(path + '/issue-payslips', json={}))
    assert repeated_issue['issued'] == 0 and repeated_issue['skipped'] == 1
    managed = await wage_view(s, task_id)
    detail_id = managed['id']
    assert checked(await patch_user(s.a, s.uid, {'employee_id': s.eid}))
    try:
        employee = await role_login(s, ['portal:access'], {})
        me = checked(await employee.get('/api/v1/auth/me'))
        assert me['employee_id'] == s.eid and not me['is_super'] and me['permissions'] == ['portal:access']
        slip, = checked(await employee.get(f'{ROOT}/my/payslips'))
        assert (slip['detail_id'], slip['period'], slip['status']) == (detail_id, PERIOD, 'locked')
        own = checked(await employee.get(f'{ROOT}/my/payslips/{detail_id}'))
        assert own['salary_rate_explanation']['employment_terms'] == terms == managed['salary_rate_explanation']['employment_terms']
        assert own['salary_rate_explanation']['day_count']['daily_work_hours'] == '7.50'
        assert (Decimal(own['gross_pay']), Decimal(own['tax']), Decimal(own['final_net_pay'])) == (
            Decimal('22110.00'), Decimal('495.30'), Decimal('21014.70'))
        lines = {row['code']: Decimal(row['amount']) for row in own['items']}
        assert lines['BASE'] == Decimal('21750.00') and lines['WORK_OT'] == Decimal('360.00')
        checked(await employee.get(f'{ROOT}/details/{detail_id}'), 403)
        checked(await employee.get(path + '/details'), 403)
        checked(await employee.get(f'/api/v1/hr/employees/{s.eid}/salary-profiles'), 403)
        assert await wage_view(s, task_id) == managed and await read_state(s) == locked_state
    finally:
        checked(await patch_user(s.a, s.uid, {'clear_employee': True}))
