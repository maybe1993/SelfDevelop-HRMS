"""年度工资实际HTTP试算、锁定、扣回与拒绝保护；全部使用隔离资料。"""
import asyncio
from datetime import date,timedelta,datetime,timezone
from decimal import Decimal as D
import pytest
import pytest_asyncio
from sqlalchemy import delete,select,text,update
from app.models.annual_payment import AnnualPaymentPlan,AnnualPayrollRecord
from app.models.annual_recovery import AnnualRecoveryEvent, AnnualRecoveryRegistration
from app.models.attendance import ShiftSchedule,PunchRecord
from app.models.attendance_lock import AttendanceLock, AttendanceLockEvent
from app.models.hr import LifecycleEvent
from app.models.payroll import PayrollDetail,PayrollTask,SalaryItem,PayslipIssue,TaxLedger
from app.models.payroll_tax_config import PayrollTaxInput
from app.models.system import Employee,User
from app.services.annual_payment_ledger import history
from tests.test_hs02_sessions import accounts
from tests.test_payroll_transactions import payroll_transactions,read_state
from tests.test_insurance_piecework_visibility import role_login
from tests.rbac_client import patch_role,patch_user


async def plan(s,months=None,opening=None):
    path=f'/api/v1/hr/employees/{s.eid}/annual-payment-plans?year=2026'
    old=await s.a.get(path);assert old.status_code==200
    r=await s.a.post(path,json=dict(expected_configuration_token=old.json()['configuration_token'],
        month_ratios=months or [dict(month=12,ratio='1')],reason='隔离年度发放核对',opening_balance=opening))
    assert r.status_code==201,r.status_code
    return r.json()


@pytest_asyncio.fixture
async def annual_api(payroll_transactions):
    s=payroll_transactions
    try:
        path=f'/api/v1/hr/employees/{s.eid}/salary-profiles'
        h=await s.a.get(path);assert h.status_code==200
        r=await s.a.put(f'/api/v1/hr/employees/{s.eid}/salary-profile',json=dict(expected_configuration_token=h.json()['configuration_token'],
            effective_from='2026-01-01',monthly_salary=None,annual_salary='120000',annual_payout_mode='quarterly',monthly_payout_ratio='1'))
        assert r.status_code==200
        async with s.factory() as db:
            for sid in s.schemes:
                base=await db.scalar(select(SalaryItem).where(SalaryItem.scheme_id==sid,SalaryItem.code=='BASE'))
                base.formula='base_salary * attendance_factor'
                db.add_all([SalaryItem(scheme_id=sid,code='ANN',name='年度集中发放',formula='annual_payment',item_type='income',calc_order=10),
                    SalaryItem(scheme_id=sid,code='PRIOR',name='以前待扣款本期扣回',formula='annual_prior_repayment',item_type='deduction',calc_order=20)])
            await db.commit()
        await plan(s)
        yield s
    finally:
        async with s.factory() as db:
            await db.execute(update(User).where(User.id.in_([s.uid,s.aid]),User.employee_id==s.eid).values(employee_id=None))
            await db.execute(delete(AnnualPayrollRecord).where(AnnualPayrollRecord.employee_id==s.eid))
            await db.execute(delete(AnnualPaymentPlan).where(AnnualPaymentPlan.employee_id==s.eid))
            await db.execute(delete(PayslipIssue).where(PayslipIssue.employee_id==s.eid))
            await db.commit()


async def trial(s,index=0,period='2026-11',client=None):
    return await (client or s.a).post('/api/v1/payroll/calculate',json=dict(period=period,scheme_id=s.schemes[index],employee_ids=[s.eid]))


async def get_detail(s,tid):
    async with s.factory() as db:return await db.scalar(select(PayrollDetail).where(PayrollDetail.task_id==tid))


async def lock(s,tid):return await s.a.post(f'/api/v1/payroll/tasks/{tid}/lock',json={})


async def prepare_31_day_month(s, period, missing_day=None, *, early_departure_day=None):
    start = date.fromisoformat(f'{period}-01')
    end = start + timedelta(days=30)
    async with s.factory() as db:
        shift=await db.scalar(select(ShiftSchedule.shift_id).where(ShiftSchedule.employee_id==s.eid).limit(1))
        for n in range(31):
            day = start + timedelta(days=n)
            db.add(ShiftSchedule(employee_id=s.eid,work_date=day,shift_id=shift))
            if day.day == missing_day:
                continue
            clock_out = 960 if day.day == early_departure_day else 1080
            for side,minute in [('punch_in',540),('punch_out',clock_out)]:
                db.add(PunchRecord(employee_id=s.eid,work_date=day,punch_type=side,punch_minute=minute,source_system='csv',
                    external_id=f'annual-{s.eid}-{day}-{side}',content_hash='b'*64))
        source=await db.scalar(select(PayrollTaxInput).where(PayrollTaxInput.employee_id==s.eid,PayrollTaxInput.period=='2026-11'))
        db.add(PayrollTaxInput(employee_id=s.eid,period=period,version=1,policy_id=source.policy_id,parameters=source.parameters,created_by=s.aid,reason='隔离个税核对'))
        await db.commit()
    r = await s.a.post('/api/v1/attendance/calculate', json=dict(employee_ids=[s.eid], start_date=str(start), end_date=str(end)))
    assert r.status_code == 200, r.text


async def december(s):
    await prepare_31_day_month(s, '2026-12')


@pytest.mark.asyncio
async def test_non_payment_month_advances_then_payment_month_reclaims_once(annual_api):
    s=annual_api;r=await trial(s);assert r.status_code==200,r.status_code
    tid=r.json()['task_id'];d=await get_detail(s,tid)
    assert d.gross_pay==d.tax==d.net_pay==0
    assert D(d.annual_payroll_basis['sources']['context']['daily_base'])==10000
    assert D(d.annual_payroll_basis['sources']['allocation']['carry_total'])==600
    async with s.factory() as db:
        assert list((await db.scalars(select(AnnualPayrollRecord).where(AnnualPayrollRecord.employee_id==s.eid))).all())==[]
    assert (await trial(s)).status_code==200
    assert (await lock(s,tid)).status_code==200
    assert (await lock(s,tid)).json()['idempotent'] is True
    await december(s)
    r=await trial(s,period='2026-12');assert r.status_code==200,r.status_code
    dec=r.json()['task_id'];d=await get_detail(s,dec)
    assert d.gross_pay==20000 and d.tax==264 and d.net_pay==18536
    assert D(d.annual_payroll_basis['sources']['allocation']['applied_total'])==1200
    assert (await lock(s,dec)).status_code==200
    async with s.factory() as db:
        records=list((await db.scalars(select(AnnualPayrollRecord).where(AnnualPayrollRecord.employee_id==s.eid).order_by(AnnualPayrollRecord.period))).all())
        assert len(records)==2 and records[0].carry_balance==600 and records[1].carry_balance==0
        ledger=await db.scalar(select(TaxLedger).where(TaxLedger.employee_id==s.eid))
        assert ledger.cumulative_special_deduction==1200 and ledger.cumulative_income==20000
    issued=await s.a.post(f'/api/v1/payroll/tasks/{dec}/issue-payslips',json={});assert issued.status_code==200
    assert (await patch_user(s.a,s.uid,dict(employee_id=s.eid))).status_code==200
    worker=await role_login(s,['portal:access'],{})
    own=await worker.get(f'/api/v1/payroll/my/payslips/{d.id}');assert own.status_code==200
    assert D(own.json()['annual_explanation']['concentrated_amount'])==20000
    assert own.json()['annual_explanation']['carry_total']=='0.00'
    assert (await worker.get(f'/api/v1/payroll/details/{d.id}')).status_code==403


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'rates,missing_day,early_departure_day,gross,absence_effect',
    [
        (('465',), 21, None, D('449.98'), D('15.02')),
        (('465',), None, None, D('465'), None),
        (('434', '496'), 21, None, D('450'), D('16')),
        (('434', '496'), 21, 22, D('446'), D('16')),
    ],
    ids=['confirmed-absence', 'full-attendance', 'confirmed-absence-with-rate-change',
         'absence-and-early-departure-with-rate-change'],
)
async def test_specialist_locks_prorated_month_with_annual_carry(
    annual_api, rates, missing_day, early_departure_day, gross, absence_effect,
):
    s = annual_api
    specialist = await role_login(s, ['payroll:read', 'payroll:calculate', 'payroll:lock'],
                                  {'payroll:view_amount': {'payroll': 'visible'}})
    prior = await trial(s, client=specialist)
    assert prior.status_code == 200, prior.text
    prior_id = prior.json()['task_id']
    prior_lock = await specialist.post(f'/api/v1/payroll/tasks/{prior_id}/lock', json={})
    assert prior_lock.status_code == 200, prior_lock.text
    prior_detail = await get_detail(s, prior_id)
    assert D(prior_detail.annual_payroll_basis['settlement']['carry']) == 600

    profile_path = f'/api/v1/hr/employees/{s.eid}/salary-profile'
    period = '2027-01'
    for day, rate in zip((1, 16), rates):
        profiles = await s.a.get(profile_path + 's')
        assert profiles.status_code == 200, profiles.text
        changed = await s.a.put(profile_path, json=dict(expected_configuration_token=profiles.json()['configuration_token'],
                                effective_from=f'{period}-{day:02d}', monthly_salary=rate))
        assert changed.status_code == 200, changed.text
    # 年度款按年核对，个人缴费垫付按员工跨年结转。
    await prepare_31_day_month(s, period, missing_day, early_departure_day=early_departure_day)
    attendance_lock_id = None
    try:
        if missing_day:
            closing_path = '/api/v1/attendance/settings/period-locks'
            absent_date = f'{period}-{missing_day:02d}'
            body = dict(employee_ids=[s.eid], start_date=absent_date, end_date=absent_date)
            review = await s.a.post(closing_path + '/preview', json=body)
            assert review.status_code == 200, review.text
            closed = await s.a.post(closing_path, json=body | dict(name='核定旷工工资衔接',
                                    reason='核对未打卡工作日', preview_token=review.json()['preview_token']))
            assert closed.status_code == 201, closed.text
            attendance_lock_id = closed.json()['id']
            assert closed.json()['closing_confirmed']

        calculated = await trial(s, period=period, client=specialist)
        assert calculated.status_code == 200, calculated.text
        task_id = calculated.json()['task_id']
        draft = await get_detail(s, task_id)
        assert draft.gross_pay == gross and draft.si_employee + draft.hf_employee == 600
        assert draft.tax == draft.net_pay == 0
        assert draft.salary_rate_basis['day_salary_proration']['mode'] == 'whole'
        assert [D(segment['monthly']) for segment in draft.salary_rate_basis['segments']] == [D(rate) for rate in rates]
        basis = draft.annual_payroll_basis
        sources = basis['sources']
        allocation = sources['allocation']
        carry = 1200 - gross
        assert D(allocation['applied_total']) == gross and D(allocation['carry_total']) == carry
        assert D(basis['prior_carry']) == D(basis['incurred_deductions']) == 600
        assert [(row['period'], row['category'], D(row['amount'])) for row in allocation['outstanding']] == [
            ('2026-11', 'social_insurance', 600 - gross),
            (period, 'housing_fund', 100),
            (period, 'social_insurance', 500),
        ]
        if missing_day:
            proof = draft.absence_payroll_basis
            assert proof['absent_minutes'] == 480
            assert D(proof['result']['pre_tax_effect']) == absence_effect
            assert D(proof['result']['pre_tax_pay']) == gross - 600
        else:
            assert draft.absence_payroll_basis is None
        if early_departure_day is not None:
            # 调薪后每个排班日折合 496 / 31 = 16 元，缺一整天及四分之一天分别少 16 元和 4 元。
            assert D(sources['fields']['early_leave_minutes']) == 120
            assert [D(sources[key]['_segmented_attendance_pay']) for key in
                    ('fields', 'restored_absence', 'restored_all')] == [D('446'), D('462'), D('466')]

        lock_path = f'/api/v1/payroll/tasks/{task_id}/lock'
        saved = await specialist.post(lock_path, json={})
        assert saved.status_code == 200, saved.text
        reader, login = await s.login()
        assert login.status_code == 200
        detail_path = f'/api/v1/payroll/details/{draft.id}'
        readback = await reader.get(detail_path)
        assert readback.status_code == 200, readback.text
        locked_detail = readback.json()
        assert locked_detail['status'] == 'locked'
        assert D(locked_detail['gross_pay']) == gross and D(locked_detail['tax']) == D(locked_detail['net_pay']) == 0
        annual = locked_detail['annual_explanation']
        assert D(annual['applied_total']) == gross and D(annual['carry_total']) == carry
        repeated = await specialist.post(lock_path, json={})
        assert repeated.status_code == 200 and repeated.json()['idempotent'] is True
        repeated_readback = await reader.get(detail_path)
        assert repeated_readback.status_code == 200, repeated_readback.text
        assert repeated_readback.json() == locked_detail
        async with s.factory() as db:
            records = (await db.scalars(select(AnnualPayrollRecord).where(AnnualPayrollRecord.employee_id == s.eid)
                                        .order_by(AnnualPayrollRecord.period))).all()
            assert [(r.period, r.carry_balance, r.created_by) for r in records] == [
                ('2026-11', 600, s.uid), (period, carry, s.uid)]
            ledger = await db.scalar(select(TaxLedger).where(TaxLedger.employee_id == s.eid, TaxLedger.tax_year == 2027))
            assert ledger.cumulative_income == gross and ledger.cumulative_special_deduction == 600
            assert ledger.cumulative_tax_paid == 0
        assert (await get_detail(s, prior_id)).annual_payroll_basis == prior_detail.annual_payroll_basis
        locked = await get_detail(s, task_id)
        assert locked.annual_payroll_basis == basis and locked.absence_payroll_basis == draft.absence_payroll_basis
    finally:
        if attendance_lock_id is not None:
            async with s.factory() as db:
                await db.execute(delete(AttendanceLockEvent).where(AttendanceLockEvent.lock_id == attendance_lock_id))
                await db.execute(delete(AttendanceLock).where(AttendanceLock.id == attendance_lock_id))
                await db.commit()


@pytest.mark.asyncio
async def test_second_task_cannot_reuse_same_month_annual_source(annual_api):
    s=annual_api
    for i in [0,1]:assert (await trial(s,i)).status_code==200
    assert (await lock(s,s.tids[0])).status_code==200
    before=await read_state(s)
    r=await lock(s,s.tids[1]);assert r.status_code==409
    assert await read_state(s)==before


@pytest.mark.asyncio
async def test_plan_changed_after_trial_rejects_lock_without_tax_or_record(annual_api):
    s=annual_api;assert (await trial(s)).status_code==200
    before=await read_state(s);await plan(s,[dict(month=11,ratio='1')])
    assert (await lock(s,s.tids[0])).status_code==409
    assert await read_state(s)==before
    async with s.factory() as db:assert not list((await db.scalars(select(AnnualPayrollRecord).where(AnnualPayrollRecord.employee_id==s.eid))).all())


@pytest.mark.asyncio
async def test_registration_failure_rolls_back_task_tax_and_record(annual_api,monkeypatch):
    s=annual_api;assert (await trial(s)).status_code==200;before=await read_state(s)
    import app.services.annual_payment_ledger as service
    original=service.record
    async def fail_after_record(*args):
        await original(*args)
        from app.services.annual_payment_projection import AnnualPaymentError
        raise AnnualPaymentError('隔离模拟登记后失败')
    monkeypatch.setattr(service,'record',fail_after_record)
    assert (await lock(s,s.tids[0])).status_code==409
    assert await read_state(s)==before
    async with s.factory() as db:assert not list((await db.scalars(select(AnnualPayrollRecord).where(AnnualPayrollRecord.employee_id==s.eid))).all())


@pytest.mark.asyncio
async def test_new_financial_explanation_hidden_and_no_blind_lock(annual_api):
    s=annual_api;assert (await trial(s)).status_code==200;d=await get_detail(s,s.tids[0])
    reader=await role_login(s,['payroll:read','payroll:lock'],{})
    r=await reader.get(f'/api/v1/payroll/details/{d.id}');assert r.status_code==200
    explanation=r.json()['annual_explanation']
    assert explanation['concentrated_amount']=='***' and explanation['carry_total']=='***'
    assert explanation['outstanding'][0]['tax_source_token']=='***'
    assert (await reader.post(f'/api/v1/payroll/tasks/{s.tids[0]}/lock',json={})).status_code==403
    page=await reader.get(f'/api/v1/payroll/tasks/{s.tids[0]}/details');assert page.status_code==200
    assert page.json()['items'][0]['gross_pay']=='***'
    assert page.json()['items'][0]['annual_explanation']['carry_total']=='***'
    assert all(i['amount']=='***' for i in page.json()['items'][0]['items'])
    assert (await patch_role(s.a,s.rid,dict(data_scope_type='self'))).status_code==200
    limited=await role_login(s,['payroll:read'],{'payroll:view_amount':{'payroll':'visible'}})
    assert (await limited.get(f'/api/v1/payroll/tasks/{s.tids[0]}/details')).status_code==404


@pytest.mark.asyncio
async def test_leave_month_settles_even_when_plan_is_later(annual_api):
    s=annual_api
    async with s.factory() as db:
        employee=await db.get(Employee,s.eid);employee.status='left';employee.leave_date=datetime(2026,11,15,tzinfo=timezone.utc)
        await db.commit()
    r=await s.a.post('/api/v1/attendance/calculate',json=dict(employee_ids=[s.eid],start_date='2026-11-01',end_date='2026-11-30'))
    assert r.status_code==200
    r=await trial(s);assert r.status_code==200,r.status_code
    d=await get_detail(s,r.json()['task_id'])
    assert d.gross_pay==5000 and d.tax==0 and d.net_pay==4400
    assert (await lock(s,s.tids[0])).status_code==200


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'annual_salary,monthly_salary,concentrated,base,gross',
    [
        pytest.param('240000', None, '36666.67', '0.00', '36666.67', id='quarterly-to-quarterly'),
        pytest.param(None, '17400', '6666.67', '8700.00', '15366.67', id='quarterly-to-monthly'),
    ],
)
async def test_same_month_rehire_settles_original_annual_pay_on_one_payslip(
    annual_api, annual_salary, monthly_salary, concentrated, base, gross,
):
    s = annual_api
    employee_path = f'/api/v1/hr/employees/{s.eid}'
    lifecycle_path = employee_path + '/lifecycle'
    task_id = s.tids[0]
    initial = await get_detail(s, task_id)
    detail_path = f'/api/v1/payroll/details/{initial.id}'

    async def assert_trial_refused(message):
        before = await s.b.get(detail_path)
        assert before.status_code == 200, before.text
        stored = await read_state(s)
        rejected = await trial(s)
        assert rejected.status_code == 409 and message in rejected.text, rejected.text
        after = await s.b.get(detail_path)
        assert after.status_code == 200, after.text
        assert after.json() == before.json()
        assert await read_state(s) == stored and stored['ledger'] is None
        async with s.factory() as db:
            assert await db.scalar(select(AnnualPayrollRecord.id).where(
                AnnualPayrollRecord.employee_id == s.eid)) is None

    async with s.factory.begin() as db:
        db.add(LifecycleEvent(employee_id=s.eid, action='hire', status_after='active',
                              effective_date=date(2026, 11, 1)))
    try:
        left = await s.a.post(lifecycle_path, json=dict(action='resign', effective_date='2026-11-15',
            last_pay_date='2026-11-20', reason='原任期结束'))
        assert left.status_code == 200 and left.json()['status_after'] == 'left', left.text
        returned = await s.a.post(lifecycle_path, json=dict(action='rehire', effective_date='2026-11-16',
            reason='同月返聘'))
        assert returned.status_code == 200 and returned.json()['status_after'] == 'probation', returned.text
        await assert_trial_refused('返聘日')

        profiles = await s.a.get(employee_path + '/salary-profiles')
        assert profiles.status_code == 200, profiles.text
        salary = await s.a.put(employee_path + '/salary-profile', json=dict(
            expected_configuration_token=profiles.json()['configuration_token'],
            effective_from='2026-11-16', annual_salary=annual_salary, monthly_salary=monthly_salary,
            annual_payout_mode='quarterly' if annual_salary else 'monthly', monthly_payout_ratio='1'))
        assert salary.status_code == 200, salary.text
        if annual_salary:
            await assert_trial_refused('年度发放计划')
            await plan(s, [dict(month=11, ratio='1')])

        calculated = await trial(s)
        assert calculated.status_code == 200, calculated.text
        assert calculated.json()['task_id'] == task_id
        locked = await lock(s, task_id)
        assert locked.status_code == 200, locked.text
        saved = await s.b.get(detail_path)
        assert saved.status_code == 200, saved.text
        statement = saved.json()
        assert statement['status'] == 'locked' and D(statement['gross_pay']) == D(gross)
        assert D(statement['si_employee']) + D(statement['hf_employee']) == 600
        # 原任期 10000 × 20/30，新年薪任期 20000 × (15/30 + 1)。
        # 改领月薪时，原任期普通月薪为零，新任期 17400 × 15/30。
        for code, amount in [('BASE', base), ('ANN', concentrated), ('SIHF', '600.00')]:
            assert [D(line['amount']) for line in statement['items'] if line['code'] == code] == [D(amount)]

        explanation = statement['annual_explanation']
        assert explanation['concentrated_amount'] == concentrated
        if annual_salary:
            assert explanation['employment_terms'] == [
                dict(start='2026-11-01', end='2026-11-20', amount='6666.67'),
                dict(start='2026-11-16', end='2026-11-30', amount='30000.00'),
            ]
        else:
            terms = statement['salary_rate_explanation']['employment_terms']
            assert [term['gross_base'] for term in terms] == ['0.00', '8700.00']
        hidden = await role_login(s, ['payroll:read'], {})
        for path in (detail_path, f'/api/v1/payroll/tasks/{task_id}/details'):
            response = await hidden.get(path)
            assert response.status_code == 200, response.text
            obscured = response.json()
            obscured = obscured['items'][0] if path != detail_path else obscured
            assert obscured['gross_pay'] == '***'
            assert all(line['amount'] == '***' for line in obscured['items'])
            hidden_annual = obscured['annual_explanation']
            assert hidden_annual['concentrated_amount'] == '***'
            if annual_salary:
                assert [term['amount'] for term in hidden_annual['employment_terms']] == ['***', '***']

        issued = await s.a.post(f'/api/v1/payroll/tasks/{task_id}/issue-payslips', json={})
        assert issued.status_code == 200, issued.text
        assert (await patch_user(s.a, s.uid, dict(employee_id=s.eid))).status_code == 200
        worker = await role_login(s, ['portal:access'], {})
        own = await worker.get(f'/api/v1/payroll/my/payslips/{initial.id}')
        assert own.status_code == 200, own.text
        assert own.json()['annual_explanation'] == explanation
        assert (await worker.get(detail_path)).status_code == 403
        async with s.factory() as db:
            slips = (await db.scalars(select(PayslipIssue).where(PayslipIssue.employee_id == s.eid))).all()
            assert [slip.detail_id for slip in slips] == [initial.id]
            ledger = await db.scalar(select(TaxLedger).where(TaxLedger.employee_id == s.eid))
            assert ledger.version == 1 and ledger.cumulative_income == D(gross)
            assert ledger.cumulative_special_deduction == 600

        if annual_salary:
            await december(s)
            next_trial = await trial(s, period='2026-12')
            assert next_trial.status_code == 200, next_trial.text
            december_id = next_trial.json()['task_id']
            next_detail = await get_detail(s, december_id)
            assert next_detail.gross_pay == 0
            assert next_detail.annual_payroll_basis['concentrated_amount'] == '0.00'
            next_lock = await lock(s, december_id)
            assert next_lock.status_code == 200, next_lock.text
            async with s.factory() as db:
                state = await history(db, s.eid, 2026)
                assert state['paid'] == 30000
                assert [row.period for row in state['rows']] == ['2026-11', '2026-12']
            unchanged = await s.b.get(detail_path)
            assert unchanged.status_code == 200 and unchanged.json() == statement
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(LifecycleEvent).where(LifecycleEvent.employee_id == s.eid))


async def save_quarterly_salary(s, effective_from, annual_salary):
    path = f'/api/v1/hr/employees/{s.eid}/salary-profile'
    before = await s.a.get(path + 's')
    assert before.status_code == 200, before.text
    saved = await s.a.put(path, json=dict(
        expected_configuration_token=before.json()['configuration_token'], effective_from=effective_from,
        annual_salary=annual_salary, monthly_salary=None, annual_payout_mode='quarterly', monthly_payout_ratio='1',
    ))
    assert saved.status_code == 200, saved.text


async def record_yearly_pay_departure(s, original_hire):
    async with s.factory.begin() as db:
        db.add(LifecycleEvent(employee_id=s.eid, action='hire', status_after='active', effective_date=original_hire))
    left = await s.a.post(f'/api/v1/hr/employees/{s.eid}/lifecycle', json=dict(
        action='resign', effective_date='2026-11-15', last_pay_date='2026-11-20', reason='原任期结束',
    ))
    assert left.status_code == 200 and left.json()['status_after'] == 'left', left.text


async def start_new_quarterly_term(s):
    returned = await s.a.post(f'/api/v1/hr/employees/{s.eid}/lifecycle', json=dict(
        action='rehire', effective_date='2026-11-16', reason='同月返聘',
    ))
    assert returned.status_code == 200 and returned.json()['status_after'] == 'probation', returned.text
    await save_quarterly_salary(s, '2026-11-16', '240000')
    return await plan(s, [dict(month=11, ratio='1')])


@pytest.mark.asyncio
async def test_prior_term_overpayment_and_open_receivable_stay_out_of_rehire_wages(annual_api):
    s = annual_api
    original_hire = date(2026, 10, 1)
    recovery_path = f'/api/v1/payroll/annual-recoveries/{s.eid}?year=2026'
    try:
        async with s.factory.begin() as db:
            employee = await db.get(Employee, s.eid)
            employee.hire_date = datetime(2026, 10, 1, tzinfo=timezone.utc)
        await plan(s, [dict(month=10, ratio='1')])
        await prepare_31_day_month(s, '2026-10')
        october_trial = await trial(s, period='2026-10')
        assert october_trial.status_code == 200, october_trial.text
        october_task = october_trial.json()['task_id']
        october_lock = await lock(s, october_task)
        assert october_lock.status_code == 200, october_lock.text
        october_detail = await get_detail(s, october_task)
        october_path = f'/api/v1/payroll/details/{october_detail.id}'
        october_wage = await s.b.get(october_path)
        assert october_wage.status_code == 200, october_wage.text
        assert october_wage.json()['status'] == 'locked' and D(october_wage.json()['gross_pay']) == 30000
        async with s.factory() as db:
            october_record = await db.scalar(select(AnnualPayrollRecord).where(
                AnnualPayrollRecord.detail_id == october_detail.id))
            assert october_record.concentrated_amount == 30000

        await record_yearly_pay_departure(s, original_hire)
        available = await s.b.get(recovery_path)
        assert available.status_code == 200, available.text
        [overpayment] = available.json()['candidates']
        assert overpayment['source_id'] == f'annual-record:{october_record.id}'
        assert overpayment['annual_entitlement'] == '16666.67'
        assert overpayment['annual_paid'] == '30000.00'
        assert overpayment['source_overpayment'] == '13333.33'
        registered = await s.a.post(recovery_path, json=dict(
            expected_configuration_token=available.json()['configuration_token'],
            request_key='prior-term-open-annual-receivable', source_id=overpayment['source_id'],
            receivable_amount='1000', effective_period='2026-11', reason='原任期年度多发款核对',
            verification_basis='分别核对原工资、个税和个人缴费后登记待收',
        ))
        assert registered.status_code == 201, registered.text
        before_debt = await s.b.get(recovery_path)
        assert before_debt.status_code == 200, before_debt.text
        [original_book] = before_debt.json()['books']
        assert original_book['record_id'] == registered.json()['id']
        assert original_book['state']['balance']['remaining'] == '1000.00'

        await start_new_quarterly_term(s)
        async with s.factory.begin() as db:
            db.add(SalaryItem(scheme_id=s.schemes[0], code='RECOVERY', name='年度多发款本期扣回',
                              formula='annual_overpayment_repayment', item_type='deduction', calc_order=30))
        calculated = await trial(s)
        assert calculated.status_code == 200, calculated.text
        task_id = calculated.json()['task_id']
        draft = await get_detail(s, task_id)
        assert draft.gross_pay == 30000
        assert draft.net_pay + draft.tax + draft.si_employee + draft.hf_employee == 30000
        saved = await lock(s, task_id)
        assert saved.status_code == 200, saved.text
        new_wage = await s.b.get(f'/api/v1/payroll/details/{draft.id}')
        assert new_wage.status_code == 200, new_wage.text
        statement = new_wage.json()
        assert statement['status'] == 'locked' and D(statement['gross_pay']) == 30000
        assert D(statement['si_employee']) + D(statement['hf_employee']) == 600
        assert [D(line['amount']) for line in statement['items'] if line['code'] == 'RECOVERY'] == [D(0)]
        explanation = statement['annual_explanation']
        assert explanation['concentrated_amount'] == '30000.00'
        assert '原任期年度款已发金额高于应发金额' in explanation['message']
        assert '单独核对' in explanation['message']
        assert explanation['employment_terms'] == [
            dict(start='2026-11-01', end='2026-11-20', amount='0.00'),
            dict(start='2026-11-16', end='2026-11-30', amount='30000.00'),
        ]

        readback = await s.b.get(october_path)
        assert readback.status_code == 200 and readback.json() == october_wage.json()
        old_wage = await get_detail(s, october_task)
        assert old_wage.tax_snapshot == october_detail.tax_snapshot
        assert old_wage.annual_payroll_basis == october_detail.annual_payroll_basis
        async with s.factory() as db:
            reloaded_record = await db.get(AnnualPayrollRecord, october_record.id)
            assert reloaded_record.digest == october_record.digest and reloaded_record.basis == october_record.basis
            ledger = await history(db, s.eid, 2026)
            [prior_term] = ledger['prior_terms']
            assert [row.period for row in prior_term['rows']] == ['2026-10'] and prior_term['paid'] == 30000
            assert [row.period for row in ledger['rows']] == ['2026-11'] and ledger['paid'] == 30000
        after_debt = await s.b.get(recovery_path)
        assert after_debt.status_code == 200, after_debt.text
        [retained_book] = after_debt.json()['books']
        assert retained_book['prior_period'] == '2026-10'
        assert retained_book['record_id'] == original_book['record_id']
        assert retained_book['state'] == original_book['state']
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(AnnualRecoveryEvent).where(AnnualRecoveryEvent.employee_id == s.eid))
            await db.execute(delete(AnnualRecoveryRegistration).where(AnnualRecoveryRegistration.employee_id == s.eid))
            await db.execute(delete(LifecycleEvent).where(LifecycleEvent.employee_id == s.eid))


@pytest.mark.asyncio
async def test_rehire_uses_confirmed_original_annual_plan_after_salary_change(annual_api):
    s = annual_api
    employee_path = f'/api/v1/hr/employees/{s.eid}'
    plan_path = employee_path + '/annual-payment-plans?year=2026'
    detail = await get_detail(s, s.tids[0])
    detail_path = f'/api/v1/payroll/details/{detail.id}'
    try:
        # 原任期 11/8 调薪，返聘后只确认了新任期的年度发放计划。
        await save_quarterly_salary(s, '2026-11-08', '180000')
        await record_yearly_pay_departure(s, date(2026, 11, 1))
        latest = await start_new_quarterly_term(s)
        before_plans = await s.b.get(plan_path)
        assert before_plans.status_code == 200, before_plans.text
        new_plan, prior_plan = before_plans.json()['items']
        assert new_plan['id'] == latest['id']
        assert not new_plan['salary_source_changed'] and prior_plan['salary_source_changed']
        before_wage = await s.b.get(detail_path)
        assert before_wage.status_code == 200, before_wage.text
        state = await read_state(s)

        rejected = await trial(s)
        assert rejected.status_code == 409, rejected.text
        assert rejected.json()['code'] == 'PAYROLL_ANNUAL_REVIEW_REQUIRED'
        assert '原任期' in rejected.text and '年度发放计划' in rejected.text

        after_plans = await s.b.get(plan_path)
        after_wage = await s.b.get(detail_path)
        assert after_plans.status_code == 200 and after_plans.json() == before_plans.json()
        assert after_wage.status_code == 200 and after_wage.json() == before_wage.json()
        assert await read_state(s) == state and state['ledger'] is None
        async with s.factory() as db:
            assert await db.scalar(select(AnnualPayrollRecord.id).where(
                AnnualPayrollRecord.employee_id == s.eid)) is None

        [review] = after_plans.json()['prior_reviews']
        assert review['plan_id'] == prior_plan['id']
        assert (review['start'], review['end'], review['concentrated_total']) == (
            '2026-11-01', '2026-11-20', '8833.33')
        hidden = await role_login(s, ['payroll:read', 'salary:write'], {})
        denied = await hidden.get(plan_path)
        assert denied.status_code == 200 and 'prior_reviews' not in denied.json()
        entry = dict(expected_configuration_token=after_plans.json()['configuration_token'],
                     month_ratios=[dict(month=11, ratio='1')], reason='核对原任期调薪及原发放计划',
                     prior_review_tokens=[review['review_token']])
        assert (await hidden.post(plan_path, json=entry)).status_code == 403
        invalid = await s.a.post(plan_path, json=dict(entry, prior_review_tokens=['0' * 64]))
        assert invalid.status_code == 409
        assert (await s.b.get(plan_path)).json() == after_plans.json()
        assert (await s.b.get(detail_path)).json() == before_wage.json()
        confirmed = await s.a.post(plan_path, json=entry)
        assert confirmed.status_code == 201, confirmed.text
        reviewed = (await s.b.get(plan_path)).json()
        assert 'prior_reviews' not in reviewed and reviewed['items'][0]['prior_confirmed']
        assert reviewed['items'][1:] == after_plans.json()['items']
        assert 'prior_confirmed' not in (await hidden.get(plan_path)).json()['items'][0]
        assert (await s.a.post(plan_path, json=entry)).status_code == 409
        assert (await s.b.get(plan_path)).json() == reviewed
        result = await trial(s)
        assert result.status_code == 200, result.text
        locked = await lock(s, result.json()['task_id'])
        assert locked.status_code == 200, locked.text
        adopted = (await s.b.get(detail_path)).json()
        assert adopted['status'] == 'locked' and D(adopted['gross_pay']) == D('38833.33')
        assert [r['amount'] for r in adopted['annual_explanation']['employment_terms']] == ['8833.33', '30000.00']
        async with s.factory() as db:
            from app.services.annual_opening_review_store import _plans
            checked = await _plans(db, s.eid, 2026)
            assert checked[confirmed.json()['id']].prior_reviews == [review]
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(LifecycleEvent).where(LifecycleEvent.employee_id == s.eid))


@pytest.mark.asyncio
async def test_task_detail_pages_change_token_after_new_trial(annual_api):
    s=annual_api;assert (await trial(s)).status_code==200
    a=await s.a.get(f'/api/v1/payroll/tasks/{s.tids[0]}/details?page_size=1')
    b=await s.a.get(f'/api/v1/payroll/tasks/{s.tids[0]}/details?page=2&page_size=1')
    assert a.status_code==b.status_code==200
    assert a.json()['total']==1 and b.json()['items']==[] and a.json()['read_token']==b.json()['read_token']
    assert (await trial(s)).status_code==200
    c=await s.a.get(f'/api/v1/payroll/tasks/{s.tids[0]}/details?page_size=1')
    assert c.json()['read_token']!=a.json()['read_token']


def test_annual_payment_does_not_inflate_daily_or_overtime_basis():
    from types import SimpleNamespace
    from app.services.payroll_inputs import MonthlyAttendance,build_payroll_fields
    from app.services.annual_payroll import fields_for
    profile=SimpleNamespace(monthly_salary=None,annual_salary=D('120000'),annual_payout_mode='quarterly',monthly_payout_ratio=D(1))
    fields=build_payroll_fields(profile=profile,attendance=MonthlyAttendance(standard_minutes=480,actual_minutes=480,workday_ot_minutes=60,scheduled_days=1),period='2026-11')
    a=fields_for(fields,dict(regular_base=D(0),daily_base=D('10000'),concentrated_amount=D('20000')))
    b=fields_for(fields,dict(regular_base=D(0),daily_base=D('10000'),concentrated_amount=D('100000')))
    assert a['base_salary']==0 and a['annual_payment']==20000
    assert a['hourly_rate']==b['hourly_rate']==D('57.47')
    assert a['total_ot_pay']==b['total_ot_pay']==D('86.21')


@pytest.mark.asyncio
async def test_legacy_locked_wage_requires_explicit_opening_and_keeps_it_hidden(annual_api):
    s=annual_api
    async with s.factory() as db:
        t=await db.get(PayrollTask,s.tids[1]);t.status='locked'
        d=await db.scalar(select(PayrollDetail).where(PayrollDetail.task_id==t.id));d.status='locked'
        await db.commit()
    path=f'/api/v1/hr/employees/{s.eid}/annual-payment-plans?year=2026'
    old=(await s.a.get(path)).json();assert old['opening_required'] and old['legacy_through']=='2026-11'
    body=dict(expected_configuration_token=old['configuration_token'],month_ratios=[dict(month=12,ratio='1')],reason='旧工资接续核对')
    assert (await s.a.post(path,json=body)).status_code==409
    opening=dict(through_period='2026-11',paid_annual='0',pending_deductions=[dict(period='2026-11',category='social_insurance',amount='600',label='十一月个人缴费垫付',tax_treatment='contribution_month')])
    r=await s.a.post(path,json=body|{'opening_balance':opening});assert r.status_code==201
    saved=(await s.a.get(path)).json()['items'][0]['opening_balance']
    assert saved['paid_annual']=='0.00' and saved['pending_deductions'][0]['amount']=='600.00'
    assert len(saved['pending_deductions'][0]['tax_source_token'])==64
    reader=await role_login(s,['payroll:read'],{})
    assert (await reader.get(path)).json()['items'][0]['opening_balance']=='***'


@pytest.mark.asyncio
@pytest.mark.parametrize('revoke',[False,True])
async def test_real_waiting_calculate_checks_permission_after_employee_lock(annual_api,revoke):
    s=annual_api
    worker=await role_login(s,['payroll:read','payroll:calculate'],{'payroll:view_amount':{'payroll':'visible'}})
    blocker=s.factory();await blocker.begin();await blocker.execute(select(Employee.id).where(Employee.id==s.eid).with_for_update())
    pending=asyncio.create_task(trial(s,client=worker))
    try:
        async def waiting():
            for _ in range(200):
                async with s.factory() as db:
                    n=await db.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND wait_event_type='Lock' AND query ILIKE '%employee%FOR%UPDATE%'"))
                if n>=1:return
                await asyncio.sleep(.025)
            raise AssertionError('工资试算没有真实进入等待')
        await asyncio.wait_for(waiting(),10);assert not pending.done()
        if revoke:assert (await patch_role(s.a,s.rid,dict(permission_codes=['payroll:read']))).status_code==200
    finally:
        await blocker.rollback();await blocker.close();r=await pending
    assert r.status_code==(401 if revoke else 200)


@pytest.mark.asyncio
@pytest.mark.parametrize('no_key',[False,True])
async def test_employee_write_lock_keeps_account_reference_compatible(annual_api,no_key):
    from app.services.attendance_freshness import lock_employees
    s=annual_api;holder=s.factory();await holder.begin()
    await lock_employees(holder,[s.eid],no_key=no_key)
    holder_pid=await holder.scalar(text('SELECT pg_backend_pid()'))
    pending=asyncio.create_task(patch_user(s.a,s.aid,dict(employee_id=s.eid)))
    try:
        if no_key:
            response=await asyncio.wait_for(asyncio.shield(pending),10)
            assert response.status_code==200 and holder.in_transaction()
        else:
            # 保存账号关联前先核对员工引用；只认本次持锁事务直接阻塞的真实引用查询。
            from tests.diagnostics.employee_reference_wait_probe import observe_employee_reference
            await asyncio.wait_for(observe_employee_reference(s,holder_pid,pending),10);assert not pending.done()
    finally:
        await holder.rollback();await holder.close();response=await pending
    assert response.status_code==200


@pytest.mark.asyncio
async def test_utc_readback_of_shanghai_hire_and_leave_keeps_calendar_pay(annual_api):
    s=annual_api
    async with s.factory() as db:
        employee=await db.get(Employee,s.eid)
        # 正常页面提交11月1日、11月2日；上海午夜在UTC读回是前一天16点。
        employee.hire_date=datetime(2026,10,31,16,tzinfo=timezone.utc)
        employee.leave_date=datetime(2026,11,1,16,tzinfo=timezone.utc)
        employee.status='left';await db.commit()
    r=await trial(s);assert r.status_code==200,r.status_code
    detail=await get_detail(s,r.json()['task_id'])
    assert detail.gross_pay==D('666.67') and detail.net_pay==D('66.67')
    context=detail.annual_payroll_basis['sources']['context']
    assert context['projection']['sources'][0]['start']=='2026-11-01'
    assert context['projection']['sources'][-1]['end_exclusive']=='2026-11-03'
