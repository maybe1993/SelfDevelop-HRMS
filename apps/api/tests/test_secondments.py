"""用真实角色、月度工资和已提交部门归属核对借调。"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select

from app.models.attendance import AttendanceShift, DailyAttendance, PunchRecord, ShiftSchedule
from app.models.hr import SalaryProfile
from app.models.insurance import EmployeeInsurance, SiPolicy, SiPolicyRate
from app.models.payroll import PayrollAdjustment, PayrollDetail, PayrollDetailItem, PayrollTask, PayslipIssue, SalaryItem, SalaryScheme, TaxLedger
from app.models.payroll_tax_config import PayrollTaxInput, PayrollTaxPolicy
from app.models.secondment import EmployeeSecondment, SecondmentPayrollAllocation
from app.models.system import Employee
from app.services.secondment import Segment, has_split_payroll
from app.services.secondment_payroll import _overtime_pay, apportion
from tests.payroll_tax_fixtures import seed_tax_configuration
from tests.rbac_client import patch_role, patch_user
from tests.test_contract_directory_read_real_role import accounts, contract_directory_reads  # noqa: F401
from tests.test_insurance_piecework_visibility import role_login


HR = '/api/v1/hr/secondments'
ATTENDANCE = '/api/v1/attendance/secondments'
PAYROLL = '/api/v1/payroll/secondments'
REVIEW = '/api/v1/payroll/secondment-review'
PAY_VISIBLE = {'payroll:view_amount': {'payroll': 'visible'}}


def ok(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


@pytest_asyncio.fixture
async def staff(contract_directory_reads):
    s = contract_directory_reads
    s.employee_id = s.cd_people[0]
    s.home_id, s.host_id = s.cd_departments
    async with s.factory() as db:
        employee = await db.get(Employee, s.employee_id)
        employee.hire_date = datetime(2026, 11, 1, tzinfo=timezone.utc)
        await db.commit()
    s.payload = dict(employee_id=s.employee_id, host_department_id=s.host_id,
                     start_date='2026-11-29', end_date='2026-12-02', reason='跨月借调演示')
    try:
        yield s
    finally:
        async with s.factory() as db:
            await db.execute(delete(EmployeeSecondment).where(EmployeeSecondment.employee_id == s.employee_id))
            await db.commit()


@pytest.mark.asyncio
async def test_only_joint_hr_manages_non_overlapping_dates_and_employee_keeps_department(staff):
    s = staff
    ok(await patch_role(s.a, s.rid, {'data_scope_type': 'dept'}))
    limited = await role_login(s, ['employee:secondment_manage'], {})
    assert (await limited.post(HR, json=s.payload)).status_code == 404
    ok(await patch_role(s.a, s.rid, {'data_scope_type': 'company'}))
    manager = await role_login(s, ['employee:secondment_manage'], {})
    loan = ok(await manager.post(HR, json=s.payload), 201)
    assert loan['home_department_id'] == s.home_id and loan['host_department_id'] == s.host_id
    assert (await manager.post(HR, json={**s.payload, 'start_date': '2026-12-02'})).status_code == 409
    assert (await manager.post(HR, json={**s.payload, 'host_department_id': s.home_id})).status_code == 409
    ok(await patch_role(s.a, s.rid, {'data_scope_type': 'dept'}))
    limited = await role_login(s, ['employee:secondment_manage'], {})
    assert (await limited.post(f"{HR}/{loan['id']}/cancel", json={'reason': '无借入部门权限'})).status_code == 404
    assert ok(await s.a.post(f"{HR}/{loan['id']}/cancel", json={'reason': '计划取消'}))['cancelled']
    ok(await s.a.post(HR, json=s.payload), 201)
    async with s.factory() as db:
        employee = await db.get(Employee, s.employee_id)
        assert employee.department_id == s.home_id
        assert await db.scalar(select(func.count()).select_from(EmployeeSecondment)
                               .where(EmployeeSecondment.employee_id == s.employee_id)) == 2


@pytest_asyncio.fixture
async def borrowed_payroll(staff):
    s = staff
    s.loan = ok(await s.a.post(HR, json=s.payload), 201)['id']
    start, end = date(2026, 11, 1), date(2026, 12, 31)
    async with s.factory() as db:
        work = AttendanceShift(code=s.cd_prefix + '-W', name='演示工作班', start_minute=540, end_minute=1080,
                               break_start_minute=720, break_end_minute=780, status='active')
        rest = AttendanceShift(code=s.cd_prefix + '-R', name='演示休息班', start_minute=0, end_minute=0,
                               shift_kind='rest', standard_minutes=0, status='active')
        scheme = SalaryScheme(code=s.cd_prefix, name='原月度工资', status='published', effective_from=start)
        policy = SiPolicy(code=s.cd_prefix, name='隔离社保配置', effective_from=start, status='active')
        db.add_all([work, rest, scheme, policy]); await db.flush()
        s.scheme_id, s.shift_ids, s.policy_id = scheme.id, [work.id, rest.id], policy.id
        db.add(SalaryProfile(employee_id=s.employee_id, effective_from=start, monthly_salary=Decimal('6000'), status='active'))
        db.add(EmployeeInsurance(employee_id=s.employee_id, policy_id=policy.id, effective_from=start,
                                 declared_base=Decimal('1000'), base_year=2026, status='active'))
        db.add_all([SiPolicyRate(policy_id=policy.id, kind=kind, employee_rate=Decimal('.01'), employer_rate=Decimal('.01'),
                                base_floor=Decimal('1000'), base_ceiling=Decimal('30000'))
                    for kind in ('pension', 'medical', 'unemployment', 'work_injury', 'maternity', 'housing')])
        db.add_all([
            SalaryItem(scheme_id=scheme.id, code='BASE', name='原固定工资', formula='base_salary', item_type='income'),
            SalaryItem(scheme_id=scheme.id, code='BONUS', name='原奖金', formula='120', item_type='income'),
            SalaryItem(scheme_id=scheme.id, code='CONTRIB', name='个人社保公积金', formula='si_employee + hf_employee', item_type='deduction'),
        ])
        for n in range((end - start).days + 1):
            day = start + timedelta(days=n)
            scheduled = day.weekday() < 5
            db.add(ShiftSchedule(employee_id=s.employee_id, work_date=day, shift_id=work.id if scheduled else rest.id))
            if scheduled:
                db.add_all([PunchRecord(employee_id=s.employee_id, work_date=day, punch_type=side, punch_minute=minute,
                    source_system='csv', external_id=f'{s.cd_prefix}-{day}-{side}', content_hash='a' * 64)
                    for side, minute in [('punch_in', 540), ('punch_out', 1080)]])
        s.tax_policy_id = await seed_tax_configuration(db, [s.employee_id], periods=('2026-11', '2026-12'), actor=s.aid)
        await db.commit()

    try:
        s.tasks, s.details = {}, {}
        ok(await s.a.post('/api/v1/attendance/calculate', json={'employee_ids': [s.employee_id],
            'start_date': start.isoformat(), 'end_date': end.isoformat()}))
        for month in ('2026-11', '2026-12'):
            result = ok(await s.a.post('/api/v1/payroll/calculate', json={
                'employee_ids': [s.employee_id], 'period': month, 'scheme_id': s.scheme_id}))
            s.tasks[month] = result['task_id']
            assert result['employee_count'] == 1
            async with s.factory() as db:
                detail = await db.scalar(select(PayrollDetail).where(PayrollDetail.task_id == result['task_id']))
                assert await has_split_payroll(db, detail)
                s.details[month] = detail.id
        yield s
    finally:
        async with s.factory() as db:
            tasks = select(PayrollTask.id).where(PayrollTask.scheme_id == s.scheme_id)
            details = select(PayrollDetail.id).where(PayrollDetail.task_id.in_(tasks))
            await db.execute(delete(SecondmentPayrollAllocation).where(SecondmentPayrollAllocation.payroll_detail_id.in_(details)))
            for model in (PayslipIssue, PayrollAdjustment, PayrollDetailItem):
                await db.execute(delete(model).where(model.detail_id.in_(details)))
            await db.execute(delete(PayrollDetail).where(PayrollDetail.task_id.in_(tasks)))
            await db.execute(delete(PayrollTask).where(PayrollTask.scheme_id == s.scheme_id))
            await db.execute(delete(SalaryItem).where(SalaryItem.scheme_id == s.scheme_id))
            await db.execute(delete(SalaryScheme).where(SalaryScheme.id == s.scheme_id))
            for model in (TaxLedger, DailyAttendance, PunchRecord, ShiftSchedule, SalaryProfile,
                          EmployeeInsurance, PayrollTaxInput):
                await db.execute(delete(model).where(model.employee_id == s.employee_id))
            await db.execute(delete(PayrollTaxPolicy).where(PayrollTaxPolicy.id == s.tax_policy_id))
            await db.execute(delete(SiPolicyRate).where(SiPolicyRate.policy_id == s.policy_id))
            await db.execute(delete(SiPolicy).where(SiPolicy.id == s.policy_id))
            await db.execute(delete(AttendanceShift).where(AttendanceShift.id.in_(s.shift_ids)))
            await db.commit()


def details_by_code(result):
    return {key['item_code']: Decimal(key['amount']) for segment in result['segments'] for key in segment['items']}


@pytest.mark.asyncio
async def test_two_departments_review_own_draft_dates_then_employee_receives_one_statement(borrowed_payroll):
    s = borrowed_payroll
    ok(await patch_role(s.a, s.rid, {'data_scope_type': 'dept'}))
    home = await role_login(s, ['attendance:read', 'payroll:read', 'payroll:calculate', 'payroll:issue_payslip'], PAY_VISIBLE)
    november = {'department_id': s.home_id, 'period': '2026-11'}
    days = ok(await home.get(f'{ATTENDANCE}/{s.loan}/days', params=november))['items']
    assert len(days) == 28 and days[-1]['work_date'] == '2026-11-28'
    first_november = ok(await home.get(f'{PAYROLL}/{s.loan}/details', params=november))
    assert first_november['status'] == 'draft' and first_november['review_pending']
    assert details_by_code(first_november) == {'BASE': Decimal('5714.29')}
    assert [row['id'] for row in ok(await home.get(f'{HR}/departments'))['items']] == [s.home_id]
    assert [row['id'] for row in ok(await home.get(f'{PAYROLL}/{s.loan}/tasks', params=november))['items']] == [s.tasks['2026-11']]
    assert (await home.get(f'{PAYROLL}/{s.loan}/details', params={**november, 'department_id': s.host_id})).status_code == 404
    assert (await home.get(f"{REVIEW}/{s.details['2026-11']}")).status_code == 404
    assert (await home.get(f"/api/v1/payroll/details/{s.details['2026-11']}")).status_code == 404
    assert (await home.get(f"/api/v1/payroll/tasks/{s.tasks['2026-11']}/details")).status_code == 404
    assert ok(await home.get('/api/v1/payroll/tasks', params={'period': '2026-11'})) == []
    assert (await home.get('/api/v1/attendance/payroll-month-review', params={
        'employee_id': s.employee_id, 'pay_month': '2026-11'})).status_code == 404
    assert (await home.post('/api/v1/payroll/calculate', json={'period': '2026-11', 'scheme_id': s.scheme_id,
        'employee_ids': [s.employee_id]})).status_code == 404

    ok(await patch_user(s.a, s.uid, {'employee_id': s.cd_people[1]}))
    host = await role_login(s, ['attendance:read', 'payroll:read'], PAY_VISIBLE)
    november['department_id'] = s.host_id
    assert [item['work_date'] for item in ok(await host.get(f'{ATTENDANCE}/{s.loan}/days', params=november))['items']] == [
        '2026-11-29', '2026-11-30']
    first_host = ok(await host.get(f'{PAYROLL}/{s.loan}/details', params=november))
    assert details_by_code(first_host) == {'BASE': Decimal('285.71')}
    assert set(first_host) == {'period', 'employee_id', 'department_id', 'status', 'review_pending', 'segments'}
    december = {**november, 'period': '2026-12'}
    assert [item['work_date'] for item in ok(await host.get(f'{ATTENDANCE}/{s.loan}/days', params=december))['items']] == [
        '2026-12-01', '2026-12-02']
    assert details_by_code(ok(await host.get(f'{PAYROLL}/{s.loan}/details', params=december))) == {'BASE': Decimal('521.74')}

    detail_id = s.details['2026-11']
    review_url = f'{REVIEW}/{detail_id}'
    review = ok(await s.a.get(review_url))
    assert [line['item_code'] for line in review['unassigned']] == ['BONUS']
    assert [line['item_code'] for line in review['personal_items']] == ['CONTRIB']
    denied = ok(await s.a.post(f"/api/v1/payroll/tasks/{s.tasks['2026-11']}/lock"), 409)
    assert denied['code'] == 'SECONDMENT_REVIEW_REQUIRED' and '原奖金' in denied['message']
    async with s.factory() as db:
        assert (await db.get(PayrollDetail, detail_id)).status == 'draft'
        assert (await db.get(PayrollTask, s.tasks['2026-11'])).status == 'calculated'
        assert await db.scalar(select(func.count()).select_from(TaxLedger).where(TaxLedger.employee_id == s.employee_id)) == 0
    payload = dict(expected_token=review['token'], reason='奖金由借入部门确认承担')
    assert (await s.a.put(review_url, json={**payload, 'items': {'BONUS': ['0', '119']}})).status_code == 409
    assert (await s.a.put(review_url, json={**payload, 'items': {'CONTRIB': ['0', '60']}})).status_code == 409
    assigned = ok(await s.a.put(review_url, json={**payload, 'items': {'BONUS': ['0', '120']}}))
    assert assigned['unassigned'] == [] and assigned['statement'] == review['statement']
    assert (await s.a.put(review_url, json={**payload, 'items': {'BONUS': ['120', '0']}})).status_code == 409
    assert details_by_code(ok(await host.get(f'{PAYROLL}/{s.loan}/details', params=november))) == {
        'BASE': Decimal('285.71'), 'BONUS': Decimal('120')}

    assert ok(await s.a.post(f"/api/v1/payroll/tasks/{s.tasks['2026-11']}/lock"))['status'] == 'locked'
    first = ok(await s.a.post(f'/api/v1/payroll/details/{detail_id}/payslip'), 201)
    assert ok(await s.a.post(f'/api/v1/payroll/details/{detail_id}/payslip'), 201)['payslip_id'] == first['payslip_id']
    assert (await s.a.post(f'{HR}/{s.loan}/cancel', json={'reason': '已锁后尝试变更'})).status_code == 409
    ok(await s.a.post(f'/api/v1/payroll/details/{detail_id}/adjustments', json={
        'adjust_type': 'supplement', 'amount': '12', 'reason': '原工资锁定后的正常补发登记'}), 201)
    assert (await s.a.post(f'{HR}/{s.loan}/cancel', json={'reason': '调整单生成后尝试变更'})).status_code == 409
    ok(await patch_user(s.a, s.uid, {'employee_id': s.employee_id}))
    specialist_scope = await role_login(s, ['payroll:read', 'payroll:issue_payslip'], PAY_VISIBLE)
    assert (await specialist_scope.post(f'/api/v1/payroll/details/{detail_id}/payslip')).status_code == 404
    employee = await role_login(s, ['portal:access'], {})
    [payslip] = ok(await employee.get('/api/v1/payroll/my/payslips'))
    assert payslip['period'] == '2026-11' and payslip['detail_id'] == detail_id


def test_overtime_only_uses_dated_paid_minutes_and_original_amount():
    home = Segment(1, date(2026, 11, 1), date(2026, 11, 28))
    host = Segment(2, date(2026, 11, 29), date(2026, 11, 30))
    basis = {'segments': [{'start': '2026-11-01', 'reference': '1740', 'workday_ot': 90}],
             'overtime_days': [
                 {'day': '2026-11-03', 'scene': 'workday', 'pay_mode': 'ot_pay', 'effective_minutes': 30},
                 {'day': '2026-11-29', 'scene': 'workday', 'pay_mode': 'compensatory', 'effective_minutes': 90},
                 {'day': '2026-11-30', 'scene': 'workday', 'pay_mode': 'ot_pay', 'effective_minutes': 60},
             ]}
    assert _overtime_pay(Decimal('22.5'), basis, [home, host], ['workday']) == [Decimal('7.50'), Decimal('15.00')]
    assert _overtime_pay(Decimal('30'), basis, [home, host], ['workday']) is None
    assert sum(apportion(Decimal('0.01'), [1, 1, 1, 1])) == Decimal('0.01')
