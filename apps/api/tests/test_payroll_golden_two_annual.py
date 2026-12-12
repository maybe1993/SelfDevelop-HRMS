"""AC-04 PAY-G21/G04，同方案两人逐月锁定与年末余额对账。仅服务器隔离库。"""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.annual_payment import AnnualPaymentPlan, AnnualPayrollRecord
from app.models.attendance import AttendanceShift, PunchRecord, ShiftSchedule
from app.models.insurance import EmployeeInsurance, SiPolicy, SiPolicyRate
from app.models.payroll import PayrollDetail, PayrollTask, SalaryItem, SalaryScheme, TaxLedger
from app.models.payroll_tax_config import PayrollTaxInput, PayrollTaxPolicy
from app.models.system import Employee
from app.services.annual_payment_ledger import history
from tests.payroll_tax_fixtures import seed_tax_configuration
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_insurance_piecework_visibility import role_login


FIRST, LAST = date(2026, 1, 1), date(2026, 12, 31)
ROOT = '/api/v1/payroll'
PERIODS = [f'2026-{month:02d}' for month in range(1, 13)]
# 年薪、月发比例、固定月发、年末余额和全年个税。两位合成员工每月个人缴费均为 600 元。
TERMS = (
    (240000, Decimal('.50'), 10000, 120000, 17640),
    (360000, Decimal('.75'), 22500, 90000, 41640),
)


def reply(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


@pytest_asyncio.fixture
async def two_annual_employees(accounts):
    sample = accounts
    sample.a, logged = await sample.login(is_admin=True)
    assert logged.status_code == 200
    prefix = 'G21-' + uuid4().hex[:12]
    async with sample.factory.begin() as db:
        people = [
            Employee(employee_no=f'{prefix}-{label}', name=f'年薪对账合成员工{label}', status='active',
                     hire_date=datetime(2026, 1, 1, tzinfo=timezone.utc))
            for label in ('A', 'B')
        ]
        scheme = SalaryScheme(code=prefix, name='两名员工年度工资合成方案', status='published', effective_from=FIRST)
        policy = SiPolicy(code=prefix, name='年度对账合成参保政策', effective_from=FIRST, status='active')
        shift = AttendanceShift(code=prefix, name='年度对账八小时班', start_minute=540, end_minute=1080,
                                break_start_minute=720, break_end_minute=780, status='active')
        db.add_all([*people, scheme, policy, shift])
        await db.flush()
        employee_ids = [person.id for person in people]
        scheme_id, policy_id, shift_id = scheme.id, policy.id, shift.id
        db.add_all([
            SalaryItem(scheme_id=scheme_id, code='BASE', name='年薪月发部分', formula='base_salary', item_type='income'),
            SalaryItem(scheme_id=scheme_id, code='ANN', name='年末集中发放', formula='annual_payment', item_type='income'),
            SalaryItem(scheme_id=scheme_id, code='SIHF', name='个人社保公积金',
                       formula='si_employee + hf_employee', item_type='deduction'),
            SalaryItem(scheme_id=scheme_id, code='PRIOR', name='以前待扣款本期扣回',
                       formula='annual_prior_repayment', item_type='deduction'),
        ])
        db.add_all([
            SiPolicyRate(policy_id=policy_id, kind=kind, employee_rate=Decimal('.01'), employer_rate=Decimal(0),
                         base_floor=Decimal(0), base_ceiling=Decimal(30000))
            for kind in ('pension', 'medical', 'unemployment', 'work_injury', 'maternity', 'housing')
        ])
        for eid in employee_ids:
            db.add(EmployeeInsurance(employee_id=eid, policy_id=policy_id, effective_from=FIRST,
                                     declared_base=Decimal(10000), base_year=2026, status='active'))
            for offset in range((LAST - FIRST).days + 1):
                day = FIRST + timedelta(days=offset)
                db.add(ShiftSchedule(employee_id=eid, work_date=day, shift_id=shift_id))
                db.add_all([
                    PunchRecord(employee_id=eid, work_date=day, punch_type=side, punch_minute=minute,
                                source_system='csv', external_id=f'{prefix}-{eid}-{day}-{side}', content_hash='d' * 64)
                    for side, minute in (('punch_in', 540), ('punch_out', 1080))
                ])
        tax_id = await seed_tax_configuration(db, employee_ids, periods=PERIODS, actor=sample.aid)
    try:
        yield sample, employee_ids, scheme_id
    finally:
        async with sample.factory.begin() as db:
            await db.execute(delete(AnnualPayrollRecord).where(AnnualPayrollRecord.employee_id.in_(employee_ids)))
            await db.execute(delete(AnnualPaymentPlan).where(AnnualPaymentPlan.employee_id.in_(employee_ids)))
            await db.execute(delete(PayrollTask).where(PayrollTask.scheme_id == scheme_id))
            await db.execute(delete(SalaryScheme).where(SalaryScheme.id == scheme_id))
            await db.execute(delete(TaxLedger).where(TaxLedger.employee_id.in_(employee_ids)))
            await db.execute(delete(PayrollTaxInput).where(PayrollTaxInput.employee_id.in_(employee_ids)))
            await db.execute(delete(PayrollTaxPolicy).where(PayrollTaxPolicy.id == tax_id))
            # 员工删除后本例考勤、档案及参保由外键级联。
            await db.execute(delete(Employee).where(Employee.id.in_(employee_ids)))
            await db.execute(delete(SiPolicy).where(SiPolicy.id == policy_id))
            await db.execute(delete(AttendanceShift).where(AttendanceShift.id == shift_id))


async def configure_annual_pay(client, employee_id, annual, fraction):
    path = f'/api/v1/hr/employees/{employee_id}'
    existing = reply(await client.get(path + '/salary-profiles'))
    salary = reply(await client.put(path + '/salary-profile', json={
        'effective_from': str(FIRST), 'annual_salary': str(annual), 'monthly_salary': None,
        'annual_payout_mode': 'bimonthly', 'monthly_payout_ratio': str(fraction),
        'expected_configuration_token': existing['configuration_token'],
    }))
    plan_url = path + '/annual-payment-plans?year=2026'
    existing = reply(await client.get(plan_url))
    plan = reply(await client.post(plan_url, json={
        'month_ratios': [{'month': 12, 'ratio': '1'}], 'reason': '逐月发放后在年底结清年度余额',
        'expected_configuration_token': existing['configuration_token'],
    }), 201)
    return salary['id'], plan['id']


def expected_month(month, regular, balance):
    def total_tax(n):
        # 合成案例累计应税收入没有超过 300,000 元。
        taxable = n * (regular - 5600) + (balance if n == 12 else 0)
        if taxable <= 36000:
            return Decimal(taxable) * Decimal('.03')
        if taxable <= 144000:
            return Decimal(taxable) * Decimal('.10') - 2520
        return Decimal(taxable) * Decimal('.20') - 16920

    dedicated = balance if month == 12 else 0
    gross, tax = regular + dedicated, total_tax(month) - total_tax(month - 1)
    return gross, tax, gross - 600 - tax


def check_view(items, expected_by_person, bases_by_person, status):
    assert len(items) == 2 and set(row['employee_id'] for row in items) == expected_by_person.keys()
    for row in items:
        employee_id = row['employee_id']
        regular, concentrated = bases_by_person[employee_id]
        assert row['status'] == status
        assert tuple(Decimal(row[key]) for key in ('gross_pay', 'tax', 'net_pay')) == expected_by_person[employee_id]
        assert Decimal(row['final_net_pay']) == Decimal(row['net_pay'])
        annual = row['annual_explanation']
        assert Decimal(annual['regular_monthly_base']) == regular
        assert Decimal(annual['concentrated_amount']) == concentrated
        assert Decimal(annual['applied_total']) == 600 and Decimal(annual['carry_total']) == 0
        assert {item['name']: Decimal(item['amount']) for item in row['items']} == {
            '年薪月发部分': regular, '年末集中发放': concentrated, '个人社保公积金': 600, '以前待扣款本期扣回': 0,
        }
    return {row['employee_id']: row['id'] for row in items}


@pytest.mark.asyncio
async def test_same_scheme_two_distinct_annual_salaries_roll_through_december(two_annual_employees):
    sample, employee_ids, scheme_id = two_annual_employees
    staff = await role_login(sample, ['payroll:read', 'payroll:calculate', 'payroll:lock'],
                            {'payroll:view_amount': {'payroll': 'visible'}})
    identity = reply(await staff.get('/api/v1/auth/me'))
    assert not identity['is_super'] and identity['user_id'] == sample.uid
    terms = dict(zip(employee_ids, TERMS, strict=True))
    sources = {
        eid: await configure_annual_pay(sample.a, eid, annual, ratio)
        for eid, (annual, ratio, _, _, _) in terms.items()
    }
    computed = reply(await sample.a.post('/api/v1/attendance/calculate', json={
        'employee_ids': employee_ids, 'start_date': str(FIRST), 'end_date': str(LAST), 'use_schedule': True,
    }))
    assert computed['computed_days'] == 2 * ((LAST - FIRST).days + 1)
    frozen = {}
    for month, period in enumerate(PERIODS, 1):
        expected_by_person = {
            eid: expected_month(month, regular, balance) for eid, (_, _, regular, balance, _) in terms.items()
        }
        bases_by_person = {
            eid: (regular, balance if month == 12 else 0) for eid, (_, _, regular, balance, _) in terms.items()
        }
        trial = reply(await staff.post(ROOT + '/calculate', json={
            'period': period, 'scheme_id': scheme_id, 'employee_ids': employee_ids,
        }))
        task_id = trial['task_id']
        detail_url = f'{ROOT}/tasks/{task_id}/details'
        draft = reply(await staff.get(detail_url))
        detail_ids = check_view(draft['items'], expected_by_person, bases_by_person, 'draft')
        async with sample.factory() as db:
            rows = (await db.scalars(select(PayrollDetail).where(PayrollDetail.task_id == task_id))).all()
            original_bases = {row.employee_id: row.annual_payroll_basis for row in rows}
            assert len(original_bases) == 2
            assert await db.scalar(select(AnnualPayrollRecord.id).where(
                AnnualPayrollRecord.employee_id.in_(employee_ids), AnnualPayrollRecord.period == period,
            )) is None

        lock_url = f'{ROOT}/tasks/{task_id}/lock'
        reply(await staff.post(lock_url, json={}))
        frozen[period] = (task_id, detail_ids, original_bases, expected_by_person, bases_by_person)

    # 用新登录读回全部工资期，年底再核对锁定重试不追加第二次发放或个税。
    reader, logged = await sample.login()
    assert logged.status_code == 200 and reader.cookies['session_id'] != staff.cookies['session_id']
    assert not reply(await reader.get('/api/v1/auth/me'))['is_super']
    december_task_id = frozen[PERIODS[-1]][0]
    retry = reply(await staff.post(f'{ROOT}/tasks/{december_task_id}/lock', json={}))
    assert retry['idempotent'] is True
    for task_id, detail_ids, _, expected_by_person, bases_by_person in frozen.values():
        locked = reply(await reader.get(f'{ROOT}/tasks/{task_id}/details'))
        assert check_view(locked['items'], expected_by_person, bases_by_person, 'locked') == detail_ids

    async with sample.factory() as db:
        for eid, (annual_salary, ratio, regular, balance, final_tax) in terms.items():
            profile_id, plan_id = sources[eid]
            used = await history(db, eid, 2026)
            assert [row.period for row in used['rows']] == PERIODS
            assert used['paid'] == balance and used['carry'] == 0
            locked_gross = locked_net = Decimal(0)
            previous = []
            for month, row in enumerate(used['rows'], 1):
                _, detail_ids, trial_bases, _, _ = frozen[row.period]
                detail = await db.get(PayrollDetail, detail_ids[eid])
                locked_gross += detail.gross_pay
                locked_net += detail.net_pay
                assert row.employee_id == eid and row.detail_id == detail.id
                assert row.basis == detail.annual_payroll_basis == trial_bases[eid]
                assert row.digest == row.basis['digest'] and row.basis['previous'] == previous
                assert row.concentrated_amount == (balance if month == 12 else 0)
                assert row.incurred_deductions == row.applied_deductions == 600 and row.carry_balance == 0
                context = row.basis['sources']['context']
                assert context['employee_id'] == eid and context['plan']['id'] == plan_id
                [source] = context['projection']['sources']
                assert source['profile_id'] == profile_id and source['payout_mode'] == 'bimonthly'
                assert Decimal(source['annual_salary']) == annual_salary and Decimal(source['monthly_ratio']) == ratio
                assert Decimal(context['projection']['regular_total']) == 12 * regular
                assert Decimal(context['projection']['concentrated_total']) == balance
                previous.append(dict(id=row.id, period=row.period, digest=row.digest))
            assert locked_gross == annual_salary and locked_net == annual_salary - 7200 - final_tax
            ledger = (await db.execute(select(TaxLedger).where(
                TaxLedger.employee_id == eid, TaxLedger.tax_year == 2026,
            ))).scalar_one()
            assert (ledger.months_paid, ledger.version, ledger.cumulative_income,
                    ledger.cumulative_special_deduction, ledger.cumulative_tax_paid) == (
                12, 12, annual_salary, 7200, final_tax,
            )
