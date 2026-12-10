"""用真实角色、月度工资和已提交部门归属核对借调。"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select

from app.models.attendance import AttendanceShift, DailyAttendance, PunchRecord, ShiftSchedule
from app.models.hr import SalaryProfile
from app.models.insurance import EmployeeInsurance, SiPolicy, SiPolicyRate
from app.models.payroll import PayrollAdjustment, PayrollDetail, PayrollDetailItem, PayrollTask, PayslipIssue, SalaryItem, SalaryScheme, TaxLedger
from app.models.payroll_tax_config import PayrollTaxInput, PayrollTaxPolicy
from app.models.secondment import EmployeeSecondment, SecondmentPayrollAllocation
from app.models.system import Department, Employee
from app.services.secondment import Segment, has_split_payroll
from app.services.secondment_payroll import _overtime_pay, apportion
from tests.payroll_tax_fixtures import seed_tax_configuration
from tests.rbac_client import patch_role, patch_user
from tests.test_contract_directory_read_real_role import accounts, contract_directory_reads  # noqa: F401
from tests.test_insurance_piecework_visibility import role_login
from tests.test_schedule_change_approval import change, enable, pending  # noqa: F401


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


@pytest.mark.asyncio
async def test_secondment_lists_and_cancellation_with_real_hr_roles(staff):
    s = staff
    loan = ok(await s.a.post(HR, json=s.payload), 201)
    cancel_url = f"{HR}/{loan['id']}/cancel"
    manage = ['employee:secondment_manage']
    departments = (s.home_id, s.host_id)
    assignments = (
        (s.cd_people[0], s.home_id, s.host_id),
        (s.cd_people[1], s.host_id, s.home_id),
    )

    async with s.factory() as db:
        employee = await db.get(Employee, s.employee_id)
        listed = {
            'id': loan['id'], 'employee_id': employee.id, 'employee_no': employee.employee_no,
            'employee_name': employee.name,
        }

    async def list_for(client, department, period='2026-11'):
        return await client.get(HR, params={'department_id': department, 'period': period})

    async def readback():
        observer, login = await s.login(is_admin=True)
        assert login.status_code == 200
        assert ok(await observer.get('/api/v1/auth/me'))['user_id'] == s.aid
        lists = [ok(await list_for(observer, department))['items'] for department in departments]
        async with s.factory() as db:
            registered = await db.get(EmployeeSecondment, loan['id'])
            person = await db.get(Employee, s.employee_id)
            return lists, (registered.cancelled_at, registered.cancelled_by, registered.cancel_reason,
                           person.department_id)

    initial = await readback()
    assert initial == ([[listed], [listed]], (None, None, None, s.home_id))

    ok(await patch_role(s.a, s.rid, {'data_scope_type': 'dept'}))
    for person_id, department, outside in assignments:
        ok(await patch_user(s.a, s.uid, {'employee_id': person_id}))
        scoped = await role_login(s, manage, {})
        for period in ('2026-11', '2026-12'):
            assert ok(await list_for(scoped, department, period)) == {
                'department_id': department, 'period': period, 'items': [listed],
            }
        assert ok(await list_for(scoped, department, '2027-01'))['items'] == []
        assert (await list_for(scoped, outside)).status_code == 404
        denied = await scoped.post(cancel_url, json={'reason': '只负责一个参与部门'})
        assert denied.status_code == 404
        assert await readback() == initial

    ok(await patch_role(s.a, s.rid, {'data_scope_type': 'company'}))
    reader = await role_login(s, ['attendance:read'], {})
    assert ok(await list_for(reader, s.home_id))['items'] == [listed]
    assert (await reader.post(cancel_url, json={'reason': '仅有考勤查看权'})).status_code == 403
    assert await readback() == initial
    employee_view = await role_login(s, ['portal:access'], {})
    assert (await list_for(employee_view, s.host_id)).status_code == 403

    hr = await role_login(s, manage, {})
    reason = '经两部门核对取消借调'
    cancelled = ok(await hr.post(cancel_url, json={'reason': reason}))
    assert cancelled['id'] == loan['id'] and cancelled['cancelled']
    assert cancelled['cancel_reason'] == reason

    lists, (cancelled_at, cancelled_by, recorded_reason, employee_department) = await readback()
    assert lists == [[], []]
    assert cancelled_at is not None
    assert (cancelled_by, recorded_reason, employee_department) == (s.uid, reason, s.home_id)

    ok(await patch_role(s.a, s.rid, {'data_scope_type': 'dept'}))
    for person_id, department, _ in assignments:
        ok(await patch_user(s.a, s.uid, {'employee_id': person_id}))
        scoped = await role_login(s, manage, {})
        for period in ('2026-11', '2026-12'):
            assert ok(await list_for(scoped, department, period))['items'] == []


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
    permissions = ['payroll:read', 'payroll:write']

    async def read_review_state():
        observer, login = await s.login(is_admin=True)
        assert login.status_code == 200
        assert ok(await observer.get('/api/v1/auth/me'))['user_id'] == s.aid
        review = ok(await observer.get(review_url))
        async with s.factory() as db:
            allocation = (await db.execute(select(
                SecondmentPayrollAllocation.basis_digest, SecondmentPayrollAllocation.allocations,
                SecondmentPayrollAllocation.recorded_by, SecondmentPayrollAllocation.reason,
            ).where(SecondmentPayrollAllocation.payroll_detail_id == detail_id))).one_or_none()
            ledger = (await db.execute(select(
                TaxLedger.tax_year, TaxLedger.cumulative_income, TaxLedger.cumulative_special_deduction,
                TaxLedger.cumulative_tax_paid, TaxLedger.months_paid, TaxLedger.version,
            ).where(TaxLedger.employee_id == s.employee_id).order_by(TaxLedger.tax_year))).all()
        return review, allocation, ledger

    initial_state = await read_review_state()
    review, initial_allocation, initial_ledger = initial_state
    assert initial_allocation is None and initial_ledger == []
    assert [line['item_code'] for line in review['unassigned']] == ['BONUS']
    assert [line['item_code'] for line in review['personal_items']] == ['CONTRIB']
    denied = ok(await s.a.post(f"/api/v1/payroll/tasks/{s.tasks['2026-11']}/lock"), 409)
    assert denied['code'] == 'SECONDMENT_REVIEW_REQUIRED' and '原奖金' in denied['message']
    async with s.factory() as db:
        assert (await db.get(PayrollDetail, detail_id)).status == 'draft'
        assert (await db.get(PayrollTask, s.tasks['2026-11'])).status == 'calculated'
        assert await db.scalar(select(func.count()).select_from(TaxLedger).where(TaxLedger.employee_id == s.employee_id)) == 0
    payload = dict(expected_token=review['token'], reason='奖金由借入部门确认承担')
    valid_allocation = {**payload, 'items': {'BONUS': ['0', '120']}}

    for scope, visibility, status in (('dept', PAY_VISIBLE, 404), ('company', {}, 403)):
        ok(await patch_role(s.a, s.rid, {'data_scope_type': scope}))
        denied_specialist = await role_login(s, permissions, visibility)
        assert (await denied_specialist.get(review_url)).status_code == status
        assert (await denied_specialist.put(review_url, json=valid_allocation)).status_code == status
        assert await read_review_state() == initial_state

    specialist = await role_login(s, permissions, PAY_VISIBLE)
    assert ok(await specialist.get(review_url)) == review
    assert (await s.a.put(review_url, json={**payload, 'items': {'BONUS': ['0', '119']}})).status_code == 409
    assert (await s.a.put(review_url, json={**payload, 'items': {'CONTRIB': ['0', '60']}})).status_code == 409
    assigned = ok(await specialist.put(review_url, json=valid_allocation))
    assert assigned['unassigned'] == [] and assigned['statement'] == review['statement']
    assert (await s.a.put(review_url, json={**payload, 'items': {'BONUS': ['120', '0']}})).status_code == 409
    saved_review, saved_allocation, saved_ledger = await read_review_state()
    assert saved_review == assigned and saved_ledger == []
    assert saved_allocation is not None
    assert saved_allocation.allocations == {'BONUS': ['0.0000', '120.0000']}
    assert saved_allocation.recorded_by == s.uid and saved_allocation.reason == payload['reason']

    ok(await patch_role(s.a, s.rid, {'data_scope_type': 'dept'}))
    host = await role_login(s, ['attendance:read', 'payroll:read'], PAY_VISIBLE)
    assert details_by_code(ok(await host.get(f'{PAYROLL}/{s.loan}/details', params=november))) == {
        'BASE': Decimal('285.71'), 'BONUS': Decimal('120')}

    assert ok(await s.a.post(f"/api/v1/payroll/tasks/{s.tasks['2026-11']}/lock"))['status'] == 'locked'
    locked_state = await read_review_state()
    locked_review, locked_allocation, locked_ledger = locked_state
    assert locked_review['status'] == 'locked'
    assert locked_review['statement'] == assigned['statement']
    assert locked_review['segments'] == assigned['segments']
    assert locked_allocation == saved_allocation
    assert len(locked_ledger) == 1

    ok(await patch_role(s.a, s.rid, {'data_scope_type': 'company'}))
    specialist = await role_login(s, permissions, PAY_VISIBLE)
    assert ok(await specialist.get(review_url)) == locked_review
    locked_change = {
        'expected_token': locked_review['token'], 'reason': '尝试修改已锁定工资的分配',
        'items': {'BONUS': ['120', '0']},
    }
    assert (await specialist.put(review_url, json=locked_change)).status_code == 409
    assert await read_review_state() == locked_state

    first = ok(await s.a.post(f'/api/v1/payroll/details/{detail_id}/payslip'), 201)
    assert ok(await s.a.post(f'/api/v1/payroll/details/{detail_id}/payslip'), 201)['payslip_id'] == first['payslip_id']
    assert (await s.a.post(f'{HR}/{s.loan}/cancel', json={'reason': '已锁后尝试变更'})).status_code == 409
    ok(await s.a.post(f'/api/v1/payroll/details/{detail_id}/adjustments', json={
        'adjust_type': 'supplement', 'amount': '12', 'reason': '原工资锁定后的正常补发登记'}), 201)
    assert (await s.a.post(f'{HR}/{s.loan}/cancel', json={'reason': '调整单生成后尝试变更'})).status_code == 409
    adjusted_review, adjusted_allocation, adjusted_ledger = await read_review_state()
    assert adjusted_review['status'] == 'adjusted'
    assert adjusted_review['statement'] == locked_review['statement']
    assert adjusted_review['segments'] == locked_review['segments']
    assert adjusted_allocation == locked_allocation and adjusted_ledger == locked_ledger

    ok(await patch_role(s.a, s.rid, {'data_scope_type': 'dept'}))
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


@pytest.mark.asyncio
async def test_borrowed_day_attendance_and_employee_change_use_normal_entries(change):
    s = change
    old_version_id = await enable(s)
    previous = (date.fromisoformat(s.day) - timedelta(days=1)).isoformat()
    loan = ok(await s.a.post(HR, json={'employee_id': s.eid, 'host_department_id': s.cd_departments[1],
        'start_date': s.day, 'end_date': s.day, 'reason': '单日借调审批演示'}), 201)
    params = {'employee_id': s.eid, 'start_date': s.day, 'end_date': s.day}
    try:
        ok(await patch_role(s.a, s.rid, {'data_scope_type': 'dept'}))
        permissions = ['attendance:read', 'attendance:write', 'attendance:calculate']
        home = await role_login(s, permissions, {})
        schedule_url = '/api/v1/attendance/schedule'
        assert ok(await home.get(schedule_url, params=params))['items'] == []
        recalc = '/api/v1/attendance/calculate'
        request = {'employee_ids': [s.eid], 'start_date': s.day, 'end_date': s.day}
        assert (await home.post(recalc, json=request)).status_code == 404

        ok(await patch_user(s.a, s.uid, {'employee_id': s.cd_people[1]}))
        host = await role_login(s, permissions, {})
        scheduled = ok(await host.get(schedule_url, params=params))
        assert [row['shift_id'] for row in scheduled['items']] == [s.old]
        assert [employee['id'] for employee in scheduled['borrowed_employees']] == [s.eid]
        assert (await host.post(recalc, json={**request, 'start_date': previous})).status_code == 404
        assert ok(await host.post(recalc, json=request))['computed_days'] == 1
        row, = ok(await host.get('/api/v1/attendance/records', params=params))['items']
        assert row['department_name'] == '目录合同隔离部门1'
        manager_payload = {'employee_id': s.eid, 'work_date': s.day, 'expected_shift_id': s.old,
                           'new_shift_id': s.new, 'reason': '借入部门核对', 'request_id': str(uuid4())}
        bad = await host.post(f'{schedule_url}/change-requests', json={**manager_payload, 'work_date': previous})
        assert bad.status_code == 404
        managed = ok(await host.post(f'{schedule_url}/change-requests', json=manager_payload), 201)
        assert managed['status'] == 'pending'

        ok(await patch_user(s.a, s.uid, {'employee_id': s.eid}))
        ok(await patch_user(s.a, s.aid, {'employee_id': s.cd_people[1]}))
        s.a, response = await s.login(is_admin=True)
        ok(response)
        async with s.factory() as db:
            department = await db.get(Department, s.cd_departments[1])
            department.leader_employee_id = s.cd_people[1]
            await db.commit()
        definition = {'nodes': [
            {'id': 'review', 'name': '借入部门负责人核对', 'type': 'approval',
             'approver_rule': {'type': 'department_manager'}},
            {'id': 'end', 'name': '结束', 'type': 'end'},
        ], 'config': {'auto_pass_same_person': False}}
        ok(await s.a.put(f'/api/v1/flow/templates/{s.flow}', json={'definition': definition}))
        ok(await s.a.post(f'/api/v1/flow/templates/{s.flow}/publish', json={}))
        employee = await role_login(s, ['portal:access'], {})
        own_url = '/api/v1/my/attendance/secondment-schedule'
        body = {key: val for key, val in manager_payload.items() if key != 'employee_id'}
        body['request_id'] = str(uuid4())
        assert (await employee.post(f'{own_url}/change-requests', json={**body, 'employee_id': s.cd_people[1]})).status_code == 422
        outside_request = {**body, 'work_date': previous, 'request_id': str(uuid4())}
        denied = await employee.post(f'{own_url}/change-requests', json=outside_request)
        assert denied.status_code == 404 and '请联系考勤管理员' in denied.text
        assert (await employee.post(f'{schedule_url}/change-requests', json={
            **outside_request, 'employee_id': s.eid})).status_code == 403
        assert ok(await employee.get(own_url, params={'period': s.day[:7]})) == {'rows': [], 'shifts': []}
        assert (await employee.post(f'{own_url}/change-requests', json=body)).status_code == 409

        config_url = '/api/v1/attendance/settings/schedule-change-versions'
        assert (await employee.get(f'{config_url}/employee-shift-options')).status_code == 403
        assert s.new in {row['id'] for row in ok(await s.a.get(f'{config_url}/employee-shift-options'))}
        old_version = next(row for row in ok(await s.a.get(config_url)) if row['id'] == old_version_id)
        ok(await s.a.post(f'{config_url}/{old_version_id}/action', json={'action': 'stopped',
            'expected_event_id': old_version['event_id'], 'reason': '明确员工备选班次'}))
        source = ok(await s.a.get(f'{config_url}/sources/{s.source}'))['digest']
        settings = {'source_id': s.source, 'expected_digest': source, 'employee_ids': [s.eid],
                    'start_date': s.day, 'end_date': s.day}
        assert (await s.a.post(config_url, json={**settings, 'employee_choice_shift_ids': [-1]})).status_code == 409
        third = ok(await s.a.post('/api/v1/attendance/shifts', json={'code': uuid4().hex[:12], 'name': '未列入备选的班次',
            'start_minute': 540, 'end_minute': 1080}), 201)['id']
        s.shift_ids.append(third)
        choice = ok(await s.a.post(config_url, json={**settings, 'employee_choice_shift_ids': [s.new]}), 201)
        assert choice['employee_choice_shift_ids'] == [s.new]
        active_choice = ok(await s.a.post(f"{config_url}/{choice['id']}/action", json={'action': 'enabled',
            'expected_event_id': 0, 'reason': '启用已核对的员工备选班次'}))
        options = ok(await employee.get(own_url, params={'period': s.day[:7]}))
        assert [row['work_date'] for row in options['rows']] == [s.day]
        assert options['rows'][0]['employee_choice_shift_ids'] == [s.new]
        assert {row['id'] for row in options['shifts']} == {s.new}
        assert (await employee.post(f'{own_url}/change-requests', json={**body, 'new_shift_id': third})).status_code == 409
        created = ok(await employee.post(f'{own_url}/change-requests', json=body), 201)
        instance_id = created['instance_id']
        assert created['status'] == 'pending'
        assert ok(await employee.get(f'/api/v1/my/requests/{instance_id}'))['status'] == 'pending'
        assert ok(await s.a.get(schedule_url, params=params))['items'][0]['shift_id'] == s.old
        work = await pending(s, instance_id)
        assert (await employee.post(f'/api/v1/my/todo/{work}/act', json={'action': 'approve'})).status_code == 404
        stopped = ok(await s.a.post(f"{config_url}/{choice['id']}/action", json={'action': 'stopped',
            'expected_event_id': active_choice['event_id'], 'reason': '暂停后重新核对'}))
        assert (await s.a.post(f'/api/v1/my/todo/{work}/act', json={'action': 'approve'})).status_code == 409
        revised = ok(await s.a.post(config_url, json={**settings, 'employee_choice_shift_ids': [third]}), 201)
        active_revised = ok(await s.a.post(f"{config_url}/{revised['id']}/action", json={'action': 'enabled',
            'expected_event_id': 0, 'reason': '取消原备选班次'}))
        rejected = await s.a.post(f'/api/v1/my/todo/{work}/act', json={'action': 'approve'})
        assert rejected.status_code == 409 and '备选班次' in rejected.text
        assert ok(await s.a.get(schedule_url, params=params))['items'][0]['shift_id'] == s.old
        assert ok(await employee.get(f'/api/v1/my/requests/{instance_id}'))['status'] == 'pending'
        ok(await s.a.post(f"{config_url}/{revised['id']}/action", json={'action': 'stopped',
            'expected_event_id': active_revised['event_id'], 'reason': '完成变更反例检查'}))
        ok(await s.a.post(f"{config_url}/{choice['id']}/action", json={'action': 'enabled',
            'expected_event_id': stopped['event_id'], 'reason': '按同一清单重新启用'}))
        second = ok(await employee.post(f'{own_url}/change-requests', json={**body, 'request_id': str(uuid4())}), 201)
        work = await pending(s, second['instance_id'])
        assert ok(await s.a.post(f'/api/v1/my/todo/{work}/act', json={'action': 'approve'}))['status'] == 'approved'
        assert ok(await s.a.get(schedule_url, params=params))['items'][0]['shift_id'] == s.new
    finally:
        async with s.factory() as db:
            department = await db.get(Department, s.cd_departments[1])
            department.leader_employee_id = None
            await db.execute(delete(DailyAttendance).where(DailyAttendance.employee_id == s.eid))
            await db.execute(delete(EmployeeSecondment).where(EmployeeSecondment.id == loan['id']))
            await db.commit()
        admin = await s.a.get('/api/v1/auth/me')
        if admin.status_code != 200:
            s.a, response = await s.login(is_admin=True)
            ok(response)
            admin = await s.a.get('/api/v1/auth/me')
        if ok(admin).get('employee_id') is not None:
            ok(await patch_user(s.a, s.aid, {'clear_employee': True}))
            s.a, response = await s.login(is_admin=True)
            ok(response)


@pytest.mark.asyncio
async def test_export_schedule_requires_explicit_role_and_uses_department_on_work_date(staff):
    from io import BytesIO
    from openpyxl import load_workbook

    s = staff
    url = '/api/v1/attendance/schedule/export'
    params = {'month': '2026-11'}
    permissions = ['attendance:read', 'attendance:schedule_export']
    ok(await s.a.post(HR, json=s.payload), 201)
    async with s.factory.begin() as db:
        target = await db.get(Employee, s.employee_id)
        target.employee_no = '000' + s.cd_prefix
        target.name = '=演示员工'
        number = target.employee_no
        shift = AttendanceShift(code=s.cd_prefix, name='演示白班', start_minute=540, end_minute=1080)
        db.add(shift)
        await db.flush()
        for day in (date(2026,11,28), date(2026,11,29), date(2026,12,1)):
            db.add(ShiftSchedule(employee_id=s.employee_id, work_date=day, shift_id=shift.id))
        shift_id = shift.id
    try:
        ok(await patch_role(s.a, s.rid, {'data_scope_type':'dept'}))
        for codes in [['attendance:read'], ['attendance:schedule_export']]:
            limited = await role_login(s, codes, {})
            assert (await limited.get(url, params=params)).status_code == 403
        for role_employee, expected in [(s.employee_id, date(2026,11,28)), (s.cd_people[1], date(2026,11,29))]:
            ok(await patch_user(s.a, s.uid, {'employee_id': role_employee}))
            worker = await role_login(s, permissions, {})
            result = await worker.get(url, params=params)
            assert result.status_code == 200 and result.headers['cache-control'] == 'private, no-store'
            book = load_workbook(BytesIO(result.content), read_only=True)
            try:
                header, row = list(book['员工排班'].rows)
                assert [cell.value for cell in header] == ['工号','姓名','排班日期','已生效班次']
                assert [cell.value for cell in row[:2]] == [number, '=演示员工']
                assert row[0].data_type == row[1].data_type == 's'
                assert row[2].value.date() == expected and row[3].value == '演示白班'
            finally:
                book.close()
        assert (await worker.get(url, params={'month':'2026-00'})).status_code == 422
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(ShiftSchedule).where(ShiftSchedule.shift_id == shift_id))
            await db.execute(delete(AttendanceShift).where(AttendanceShift.id == shift_id))
