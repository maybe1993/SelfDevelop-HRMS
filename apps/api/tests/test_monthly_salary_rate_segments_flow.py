"""排班日数加权月薪、加班发生日基数及锁定工资；仅在服务器隔离库执行。"""
from datetime import date
from decimal import Decimal
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.core.session import invalidate_sessions_for_users
from app.models.attendance import AttendanceChange, AttendanceShift, DailyAttendance, LeaveRecord, PunchRecord, ShiftSchedule
from app.models.hr import LifecycleEvent
from app.models.payroll import PayrollDetail, PayrollDetailItem, PayrollTask, PayslipIssue, SalaryItem, TaxLedger
from app.models.system import Role, RolePermission, User, UserRole
from app.services import salary_contract_basis
from app.services.payroll_rate_segments import disputed_basis
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_insurance_piecework_visibility import role_login
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401
from tests.test_piecework import ROOT as PIECEWORK
from tests.test_piecework import approve, payload, piecework_state, set_piecework_price, submit  # noqa: F401
from tests.test_piecework_prices import detail as piecework_detail, input_row


ROOT = '/api/v1'
WORK_DAYS = {2, 3, 16, 17, 18}


def day(number):
    return date(2026, 11, number)


async def save_salary(s, number, amount):
    path = f'{ROOT}/hr/employees/{s.eid}/salary-profile'
    read = await s.a.get(path + 's')
    assert read.status_code == 200
    result = await s.a.put(path, json={'effective_from': day(number).isoformat(), 'monthly_salary': amount,
                                      'expected_configuration_token': read.json()['configuration_token']})
    assert result.status_code == 200


async def recalculate_attendance(s):
    result = await s.a.post(ROOT + '/attendance/calculate', json={
        'employee_ids': [s.eid], 'start_date': day(1).isoformat(), 'end_date': day(30).isoformat()})
    assert result.status_code == 200


async def assign(s, items):
    result = await s.a.post(ROOT + '/attendance/schedule/assign', json={'items': [
        {'employee_id': s.eid, 'work_date': day(n).isoformat(), 'shift_id': shift_id} for n, shift_id in items]})
    assert result.status_code == 200


async def wage(s):
    return await s.retrial(0)


async def lock(s):
    return await s.a.post(f'{ROOT}/payroll/tasks/{s.tids[0]}/lock', json={})


async def independently_read_wage(s, detail_id):
    response = await s.b.get(f'{ROOT}/payroll/details/{detail_id}')
    assert response.status_code == 200, response.text
    return response.json()


async def statement(s):
    async with s.factory() as db:
        task = (await db.execute(select(PayrollTask.__table__).where(PayrollTask.id == s.tids[0]))).mappings().one()
        detail = (await db.execute(select(PayrollDetail.__table__).where(
            PayrollDetail.task_id == task['id'], PayrollDetail.employee_id == s.eid))).mappings().one()
        items = (await db.execute(select(PayrollDetailItem.__table__).where(
            PayrollDetailItem.detail_id == detail['id']))).mappings().all()
        tax = (await db.execute(select(TaxLedger.__table__).where(TaxLedger.employee_id == s.eid))).mappings().all()
        return {'task': dict(task), 'detail': dict(detail), 'lines': {r['item_code']:dict(r) for r in items},
                'tax': [dict(r) for r in tax]}


async def verify_pay(s, base, overtime):
    state = await statement(s)
    assert state['lines']['BASE']['amount'] == Decimal(base)
    assert state['lines']['WORK_OT']['amount'] == Decimal(overtime)
    assert state['detail']['gross_pay'] == Decimal(base) + Decimal(overtime)
    return state


@pytest_asyncio.fixture
async def rates_case(payroll_transactions):
    s = payroll_transactions
    added = []
    try:
        for kind, start, end in [('rest', 0, 0), ('fixed', 540, 780)]:
            made = await s.a.post(ROOT + '/attendance/shifts', json={
                'code': 'RATE-' + uuid4().hex[:10], 'name': '休息班' if kind == 'rest' else '四小时短班',
                'shift_kind': kind, 'start_minute': start, 'end_minute': end})
            assert made.status_code == 201
            added.append(made.json()['id'])
        s.rest, short = added
        await assign(s, [(n, s.rest) for n in range(1,31) if n not in WORK_DAYS] + [(17, short)])
        # 原始卡只保留实际出勤日期；2日和16日各延后一小时，17日13时结束短班，18日全天请假。
        async with s.factory() as db:
            punches = list((await db.scalars(select(PunchRecord).where(PunchRecord.employee_id == s.eid))).all())
            for punch in punches:
                n = punch.work_date.day
                if n not in WORK_DAYS or n == 18:
                    await db.delete(punch)
                elif punch.punch_type == 'punch_out':
                    if n in (2,16):
                        punch.punch_minute = 1140
                    elif n == 17:
                        punch.punch_minute = 780
            db.add(SalaryItem(scheme_id=s.schemes[0], code='WORK_OT', name='工作日加班费',
                              formula='workday_ot_pay', item_type='income'))
            await db.commit()
        leave = await s.a.post(ROOT + '/attendance/leaves', json={
            'employee_id': s.eid, 'leave_type': 'personal', 'start_date': day(18).isoformat(),
            'end_date': day(18).isoformat(), 'leave_days': 1, 'reason': '合成调薪排班核对'})
        assert leave.status_code == 201
        await recalculate_attendance(s)
        async with s.factory() as db:
            rows = {r.work_date.day:r for r in (await db.scalars(select(DailyAttendance).where(
                DailyAttendance.employee_id == s.eid))).all()}
            assert len(rows) == 30 and rows[17].standard_minutes == 240
            assert rows[18].leave_minutes == 480 and rows[18].actual_minutes == 0
            assert {n:r.workday_ot_minutes for n,r in rows.items() if r.workday_ot_minutes} == {2:60,16:60}
            assert all(r.restday_ot_minutes == r.holiday_ot_minutes == 0 for r in rows.values())
        await save_salary(s, 1, '8700')
        yield s
    finally:
        async with s.factory() as db:
            leave_ids = select(LeaveRecord.id).where(LeaveRecord.employee_id == s.eid)
            await db.execute(delete(AttendanceChange).where(AttendanceChange.employee_id == s.eid,
                                                            AttendanceChange.leave_record_id.in_(leave_ids)))
            await db.execute(delete(LeaveRecord).where(LeaveRecord.employee_id == s.eid))
            await db.execute(delete(DailyAttendance).where(DailyAttendance.employee_id == s.eid,
                                                           DailyAttendance.shift_id.in_(added)))
            await db.execute(delete(ShiftSchedule).where(ShiftSchedule.employee_id == s.eid,
                                                         ShiftSchedule.shift_id.in_(added)))
            await db.execute(delete(AttendanceShift).where(AttendanceShift.id.in_(added)))
            await db.commit()


@pytest_asyncio.fixture
async def rates_rehire_case(rates_case):
    s = rates_case
    await save_salary(s, 1, '13050')
    async with s.factory.begin() as db:
        db.add(LifecycleEvent(employee_id=s.eid, action='hire', status_after='active', effective_date=day(1)))
    lifecycle = f'{ROOT}/hr/employees/{s.eid}/lifecycle'
    try:
        resigned = await s.a.post(lifecycle, json=dict(action='resign', effective_date=str(day(15)),
            last_pay_date=str(day(20)), reason='合成原任期结束，计薪至20日'))
        assert resigned.status_code == 200, resigned.text
        rehired = await s.a.post(lifecycle, json=dict(action='rehire', effective_date=str(day(16)), reason='合成同月返聘'))
        assert rehired.status_code == 200, rehired.text
        await save_salary(s, 16, '26100')
        yield s
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(PayslipIssue).where(PayslipIssue.employee_id == s.eid))
            await db.execute(delete(LifecycleEvent).where(LifecycleEvent.employee_id == s.eid))


@pytest.mark.asyncio
async def test_real_payroll_uses_scheduled_days_for_base_and_each_overtime_date_for_rate(rates_case):
    s = rates_case
    await save_salary(s, 16, '17400')
    result = await wage(s)
    assert result.status_code == 200
    # (8700×2 + 17400×3) ÷ 5 = 13920。旧标准1小时75，新标准1小时150。
    await verify_pay(s, '13920', '225')
    assert (await lock(s)).status_code == 200
    locked = await verify_pay(s, '13920', '225')
    assert locked['task']['status'] == 'locked' and locked['tax']


@pytest.mark.asyncio
async def test_new_rate_after_trial_requires_recalculation_before_salary_lock(rates_case):
    s = rates_case
    assert (await wage(s)).status_code == 200
    first = await verify_pay(s, '8700', '150')
    await save_salary(s, 16, '17400')
    denied = await lock(s)
    assert denied.status_code == 409
    assert await statement(s) == first
    assert (await wage(s)).status_code == 200
    await verify_pay(s, '13920', '225')
    assert (await lock(s)).status_code == 200


@pytest.mark.asyncio
async def test_new_salary_profile_keeps_already_locked_wage_items_and_tax(rates_case):
    s = rates_case
    assert (await wage(s)).status_code == 200
    assert (await lock(s)).status_code == 200
    original = await verify_pay(s, '8700', '150')
    await save_salary(s, 16, '17400')
    assert (await wage(s)).status_code in (404,409)
    assert await statement(s) == original


@pytest.mark.asyncio
async def test_missing_roster_day_blocks_split_salary_until_hr_assigns_actual_rest(rates_case):
    s = rates_case
    await save_salary(s, 16, '17400')
    clear = await s.a.delete(ROOT + '/attendance/schedule', params={
        'employee_id': s.eid, 'start_date': day(8).isoformat(), 'end_date': day(8).isoformat()})
    assert clear.status_code == 200
    before = await statement(s)
    rejected = await wage(s)
    assert rejected.status_code in (404,409)
    assert await statement(s) == before
    await assign(s, [(8, s.rest)])
    await recalculate_attendance(s)
    assert (await wage(s)).status_code == 200
    await verify_pay(s, '13920', '225')


@pytest.mark.asyncio
async def test_full_month_explicit_rest_with_two_rates_needs_hr_review(rates_case):
    s = rates_case
    await save_salary(s, 16, '17400')
    async with s.factory() as db:
        await db.execute(delete(PunchRecord).where(PunchRecord.employee_id == s.eid))
        await db.commit()
    # 先按正常流程取消这笔假，保证这项检查只考察全月排休。
    async with s.factory() as db:
        leave_id = await db.scalar(select(LeaveRecord.id).where(LeaveRecord.employee_id == s.eid))
    cancel = await s.a.patch(f'{ROOT}/attendance/leaves/{leave_id}', json={'status':'cancelled'})
    assert cancel.status_code == 200
    await assign(s, [(n, s.rest) for n in WORK_DAYS])
    await recalculate_attendance(s)
    before = await statement(s)
    rejected = await wage(s)
    assert rejected.status_code in (404,409)
    assert await statement(s) == before


@pytest.mark.asyncio
@pytest.mark.parametrize('last_pay,proportional,expected', [(20, False, '14500'), (15, True, '12250')])
async def test_two_hires_one_slip_independent_salary_once_per_month(rates_case, last_pay, proportional, expected):
    """离职后继续计薪的日期可与新任期重叠。两段加班归实际工作日。"""
    from sqlalchemy import update
    from tests.rbac_client import patch_user

    s = rates_case
    async with s.factory.begin() as db:
        db.add(LifecycleEvent(employee_id=s.eid, action='hire', status_after='active', effective_date=day(1)))
        if proportional:
            item = await db.scalar(select(SalaryItem).where(
                SalaryItem.scheme_id == s.schemes[0], SalaryItem.code == 'BASE'))
            item.formula = 'base_salary * attendance_factor'
    path = f'{ROOT}/hr/employees/{s.eid}/lifecycle'
    try:
        leave = await s.a.post(path, json=dict(action='resign', effective_date=str(day(15)),
            last_pay_date=str(day(last_pay)), reason='原任期结束'))
        assert leave.status_code == 200, leave.text
        returned = await s.a.post(path, json=dict(action='rehire', effective_date=str(day(16)), reason='同月返聘'))
        assert returned.status_code == 200, returned.text
        before = await statement(s)
        before_read = await independently_read_wage(s, before['detail']['id'])
        refused = await wage(s)
        assert refused.status_code == 409 and '返聘日' in refused.text
        assert await independently_read_wage(s, before['detail']['id']) == before_read
        assert await statement(s) == before
        await save_salary(s, 16, '17400')
        trial = await wage(s)
        assert trial.status_code == 200, trial.text
        # 旧段 8700 × 20/30 或 15/30，新段 17400 × 15/30。
        # 18 日请假一天，按出勤发放时只扣这一天的 17400 ÷ 21.75 = 800。
        draft = await verify_pay(s, expected, '225')
        assert draft['lines']['SIHF']['amount'] == Decimal('600')
        terms = draft['detail']['salary_rate_basis']['employment_terms']
        assert [r['gross_base'] for r in terms] == ['4350.00' if proportional else '5800.00', '8700.00']
        assert [r['overtime_pay'] for r in terms] == ['75.00', '150.00']
        assert [r['workdays'] for r in terms] == [2, 3]
        assert terms[0]['end'] == str(day(last_pay)) and terms[1]['start'] == str(day(16))
        locked = await lock(s)
        assert locked.status_code == 200, locked.text
        posted = await verify_pay(s, expected, '225')
        assert len(posted['tax']) == 1
        detail_id = posted['detail']['id']
        review = await s.b.get(f'{ROOT}/payroll/details/{detail_id}')
        assert review.json()['salary_rate_explanation']['employment_terms'] == terms
        assert (await s.a.post(f'{ROOT}/payroll/tasks/{s.tids[0]}/issue-payslips',json={})).status_code == 200
        assert (await patch_user(s.a,s.uid,dict(employee_id=s.eid))).status_code == 200
        worker = await role_login(s, ['portal:access'], {})
        own = await worker.get(f'{ROOT}/payroll/my/payslips/{detail_id}')
        assert own.status_code == 200 and own.json()['salary_rate_explanation']['employment_terms'] == terms
        assert (await worker.get(f'{ROOT}/payroll/details/{detail_id}')).status_code == 403
        async with s.factory() as db:
            issued = (await db.scalars(select(PayslipIssue).where(PayslipIssue.employee_id == s.eid))).all()
            assert len(issued) == 1
    finally:
        async with s.factory.begin() as db:
            await db.execute(update(User).where(User.id == s.uid, User.employee_id == s.eid).values(employee_id=None))
            await db.execute(delete(PayslipIssue).where(PayslipIssue.employee_id == s.eid))
            await db.execute(delete(LifecycleEvent).where(LifecycleEvent.employee_id == s.eid))


@pytest.mark.asyncio
@pytest.mark.parametrize('resigns_again', [False, True], ids=['active-after-rehire', 'resigns-again'])
async def test_rehire_rounds_workday_overtime_for_each_paid_term(rates_case, resigns_again):
    s = rates_case
    path = f'{ROOT}/hr/employees/{s.eid}/lifecycle'
    records_path = f'{ROOT}/attendance/records'
    old_term_dates = {'employee_id': s.eid, 'start_date': str(day(1)), 'end_date': str(day(15))}
    await save_salary(s, 1, '8702')
    async with s.factory.begin() as db:
        db.add(LifecycleEvent(employee_id=s.eid, action='hire', status_after='active', effective_date=day(1)))
    try:
        old = await s.b.get(records_path, params=old_term_dates)
        assert old.status_code == 200, old.text
        assert old.json()['total'] == 15
        assert {row['work_date']: row['workday_ot_minutes'] for row in old.json()['items']
                if row['workday_ot_minutes']} == {str(day(2)): 60}
        departed = await s.a.post(path, json={
            'action': 'resign', 'effective_date': str(day(15)), 'last_pay_date': str(day(15)),
            'reason': '原任期结束',
        })
        assert departed.status_code == 200, departed.text
        returned = await s.a.post(path, json={
            'action': 'rehire', 'effective_date': str(day(16)), 'reason': '同月返聘',
        })
        assert returned.status_code == 200, returned.text
        await save_salary(s, 16, '8702')
        if resigns_again:
            departed = await s.a.post(path, json={
                'action': 'resign', 'effective_date': str(day(25)), 'last_pay_date': str(day(30)),
                'reason': '新任期结束，计薪至月底',
            })
            assert departed.status_code == 200 and departed.json()['status_after'] == 'left', departed.text
            # 夹具原先为26日至30日生成了空的休息日报。移除这些无在岗日期的测试资料。
            async with s.factory.begin() as db:
                await db.execute(delete(DailyAttendance).where(
                    DailyAttendance.employee_id == s.eid, DailyAttendance.work_date >= day(26),
                    DailyAttendance.shift_id == s.rest))
                await db.execute(delete(ShiftSchedule).where(
                    ShiftSchedule.employee_id == s.eid, ShiftSchedule.work_date >= day(26),
                    ShiftSchedule.shift_id == s.rest))
            tail = await s.b.get(records_path, params={
                'employee_id': s.eid, 'start_date': str(day(26)), 'end_date': str(day(30)),
            })
            assert tail.status_code == 200 and tail.json()['total'] == 0, tail.text

        trial = await wage(s)
        assert trial.status_code == 200, trial.text
        draft = await verify_pay(s, '8702', '150.04')
        basis = draft['detail']['salary_rate_basis']
        terms = basis['employment_terms']
        assert [(term['start'], term['end'], term['gross_base'], term['overtime_pay']) for term in terms] == [
            (str(day(1)), str(day(15)), '4351.00', '75.02'),
            (str(day(16)), str(day(30)), '4351.00', '75.02'),
        ]
        assert [(row['day'], row['effective_minutes']) for row in basis['overtime_days']] == [
            (str(day(2)), 60), (str(day(16)), 60),
        ]
        if resigns_again:
            [first, second] = basis['employment_dates']
            assert (first['last_work_date'], second['last_work_date'], second['last_pay_date']) == (
                str(day(15)), str(day(25)), str(day(30)),
            )
            assert second['continuation_days'] == 5
        locked = await lock(s)
        assert locked.status_code == 200, locked.text
        posted = await verify_pay(s, '8702', '150.04')
        assert posted['detail']['salary_rate_basis'] == basis and posted['detail']['status'] == 'locked'
        readback = await independently_read_wage(s, posted['detail']['id'])
        assert readback['salary_rate_explanation']['employment_terms'] == terms
        current = await s.b.get(records_path, params=old_term_dates)
        assert current.status_code == 200, current.text
        assert current.json() == old.json()
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(LifecycleEvent).where(LifecycleEvent.employee_id == s.eid))


@pytest.mark.asyncio
async def test_contract_dispute_included_for_paid_term_without_scheduled_work(monkeypatch):
    db = object()
    old_id, new_id = 41, 42
    lookup = AsyncMock(side_effect=lambda _db, _employee, ids: {old_id}.intersection(ids))
    monkeypatch.setattr(salary_contract_basis, 'disputed_profile_ids', lookup)
    standard = {'monthly': '8702.00', 'annual': None, 'workday_ot': 0, 'restday_ot': 0, 'holiday_ot': 0}
    basis = {
        'employment_terms': [
            {'start': str(day(1)), 'end': str(day(15)), 'workdays': 0, 'gross_base': '4351.00'},
            {'start': str(day(16)), 'end': str(day(30)), 'workdays': 3, 'gross_base': '4351.00'},
        ],
        'segments': [
            {**standard, 'start': str(day(1)), 'profile_id': old_id, 'workdays': 0},
            {**standard, 'start': str(day(16)), 'profile_id': new_id, 'workdays': 3},
        ],
    }
    assert await disputed_basis(db, 101, basis)
    lookup.assert_awaited_once()
    checked_db, employee_id, profile_ids = lookup.await_args.args
    assert checked_db is db and employee_id == 101 and set(profile_ids) == {old_id, new_id}


@pytest_asyncio.fixture
async def rehire_piecework_specialists(payroll_transactions):
    """两个独立薪资专员账号均用正常登录，员工账号沿用计件夹具。"""
    s = payroll_transactions
    role_ids, user_ids, clients = [], [], []
    role_permissions = (
        ('录入', ['payroll:piecework_read', 'payroll:piecework_write', 'payroll:piecework_review',
                 'payroll:calculate', 'payroll:lock', 'payroll:issue_payslip']),
        ('审核', ['payroll:piecework_read', 'payroll:piecework_review', 'payroll:read']),
    )
    try:
        for label, permissions in role_permissions:
            username = 'rehire_pw_' + uuid4().hex[:12]
            role = await s.a.post(f'{ROOT}/rbac/roles', json={
                'code': username, 'name': f'计件合成薪资专员（{label}）',
                'data_scope_type': 'company', 'permission_codes': permissions,
                'field_visibility': {'payroll:view_amount': {'piecework': 'visible', 'payroll': 'visible'}},
            })
            assert role.status_code == 201, role.text
            role_ids.append(role.json()['id'])
            async with s.factory.begin() as db:
                password_hash = (await db.get(User, s.uid)).password_hash
                user = User(username=username, password_hash=password_hash, status='active',
                            must_change_password=False)
                db.add(user)
                await db.flush()
                user_ids.append(user.id)
                db.add(UserRole(user_id=user.id, role_id=role_ids[-1]))
            client = s.client()
            login = await client.post(f'{ROOT}/auth/login', json={'username': username, 'password': s.password})
            assert login.status_code == 200, login.text
            client.headers['X-CSRF-Token'] = client.cookies['csrf_token']
            identity = await client.get(f'{ROOT}/auth/me')
            assert identity.status_code == 200, identity.text
            assert identity.json()['user_id'] == user_ids[-1] and not identity.json()['is_super']
            clients.append(client)
        yield tuple(zip(clients, user_ids, strict=True))
    finally:
        await invalidate_sessions_for_users(s.redis, user_ids)
        async with s.factory.begin() as db:
            await db.execute(delete(UserRole).where(UserRole.user_id.in_(user_ids)))
            await db.execute(delete(User).where(User.id.in_(user_ids)))
            await db.execute(delete(RolePermission).where(RolePermission.role_id.in_(role_ids)))
            await db.execute(delete(Role).where(Role.id.in_(role_ids)))


@pytest.mark.asyncio
async def test_same_department_rehire_piecework_is_reviewed_by_term_and_paid_in_one_slip(
    rehire_piecework_specialists, piecework_state, rates_case,
):
    # 专员夹具先建立，等计件夹具清理提交及审核记录后再删除专员。
    s = rates_case
    assert s is piecework_state
    (writer, writer_id), (reviewer, reviewer_id) = rehire_piecework_specialists
    period = '2026-11'
    lifecycle = f'{ROOT}/hr/employees/{s.eid}/lifecycle'
    trial_input = {'period': period, 'scheme_id': s.schemes[0], 'employee_ids': [s.eid]}
    project = '同部门两段计件-' + uuid4().hex[:10]
    price = await set_piecework_price(s, '5', project=project, department_id=s.did)
    async with s.factory.begin() as db:
        db.add(LifecycleEvent(employee_id=s.eid, action='hire', status_after='active',
                              effective_date=day(1), department_after=s.did))
    try:
        original_line = input_row(project, '10', department_id=s.did, price_id=price['id'])
        original_id = await submit(s, payload(s, rows=[original_line]), client=writer)
        reviewed = await approve(s, original_id, client=reviewer)
        assert reviewed.status_code == 200, reviewed.text
        original = await piecework_detail(s, original_id)
        assert original['created_by'] == writer_id and original['review']['actor_id'] == reviewer_id
        assert original['status'] == 'approved' and original['amount'] == '50.00'
        assert 'work_term' not in original['lines'][0]
        trial = await writer.post(f'{ROOT}/payroll/calculate', json=trial_input)
        assert trial.status_code == 200, trial.text
        before = await statement(s)
        assert before['detail']['piecework_payroll_basis']['version_id'] == original_id
        assert before['lines']['PIECE']['amount'] == Decimal('50')

        resigned = await s.a.post(lifecycle, json={
            'action': 'resign', 'effective_date': str(day(15)), 'last_pay_date': str(day(20)),
            'reason': '原任期结束',
        })
        assert resigned.status_code == 200, resigned.text
        rehired = await s.a.post(lifecycle, json={
            'action': 'rehire', 'effective_date': str(day(16)), 'reason': '同部门返聘',
        })
        assert rehired.status_code == 200, rehired.text
        await save_salary(s, 16, '17400')
        before_read = await independently_read_wage(s, before['detail']['id'])
        refused = await writer.post(f'{ROOT}/payroll/calculate', json=trial_input)
        assert refused.status_code == 409, refused.text
        assert refused.json()['code'] == 'PAYROLL_PIECEWORK_REVIEW_REQUIRED'
        assert await independently_read_wage(s, before['detail']['id']) == before_read
        assert await statement(s) == before

        first = input_row(project, '3', department_id=s.did, price_id=price['id'], work_term=str(day(1)))
        second = input_row(project, '8', department_id=s.did, price_id=price['id'], work_term=str(day(16)))
        partial = payload(s, rows=[first])
        partial['entries'][0]['expected_version_id'] = original_id
        refused = await writer.post(f'{PIECEWORK}/batches', json=partial)
        assert refused.status_code == 409, refused.text
        assert refused.json()['code'] == 'PIECEWORK_REVIEW_REQUIRED'
        assert await piecework_detail(s, original_id, client=reviewer) == original

        version_id = await submit(s, payload(s, rows=[first, second]), client=writer)
        pending = await piecework_detail(s, version_id, client=reviewer)
        assert pending['sheet_id'] == original['sheet_id'] and pending['version'] == original['version'] + 1
        assert pending['created_by'] == writer_id and pending['status'] == 'pending' and pending['review'] is None
        expected_lines = [(str(day(1)), s.did, '15.00'), (str(day(16)), s.did, '40.00')]
        assert [(row['work_term'], row['department_id'], row['amount']) for row in pending['lines']] == expected_lines
        self_review = await approve(s, version_id, client=writer)
        assert self_review.status_code == 409, self_review.text
        assert '不能审核自己' in self_review.json()['message']
        assert await piecework_detail(s, version_id, client=reviewer) == pending
        before_read = await independently_read_wage(s, before['detail']['id'])
        refused = await writer.post(f'{ROOT}/payroll/calculate', json=trial_input)
        assert refused.status_code == 409 and '尚未审核' in refused.json()['message']
        assert await independently_read_wage(s, before['detail']['id']) == before_read
        assert await statement(s) == before

        reviewed = await approve(s, version_id, client=reviewer)
        assert reviewed.status_code == 200, reviewed.text
        current = await piecework_detail(s, version_id)
        assert current['status'] == 'approved' and current['review']['actor_id'] == reviewer_id
        trial = await writer.post(f'{ROOT}/payroll/calculate', json=trial_input)
        assert trial.status_code == 200, trial.text
        assert trial.json()['task_id'] == s.tids[0] and trial.json()['employee_count'] == 1
        draft = await statement(s)
        proof = draft['detail']['piecework_payroll_basis']
        assert (proof['version_id'], proof['review']['id'], proof['amount']) == (
            version_id, current['review']['id'], '55.00',
        )
        assert proof['parameters']['lines'] == current['lines'] == pending['lines']
        assert {k: draft['lines'][k]['amount'] for k in ('BASE', 'WORK_OT', 'PIECE', 'SIHF')} == {
            'BASE': Decimal('14500'), 'WORK_OT': Decimal('225'), 'PIECE': Decimal('55'), 'SIHF': Decimal('600'),
        }
        assert draft['detail']['gross_pay'] == Decimal('14780')
        assert (draft['detail']['si_employee'], draft['detail']['hf_employee']) == (Decimal('500'), Decimal('100'))
        assert not draft['tax']

        task = f'{ROOT}/payroll/tasks/{s.tids[0]}'
        locked = await writer.post(task + '/lock', json={})
        assert locked.status_code == 200, locked.text
        posted = await statement(s)
        assert posted['task']['locked_by_user_id'] == writer_id
        assert posted['detail']['status'] == 'locked' and posted['lines'] == draft['lines']
        assert posted['detail']['piecework_payroll_basis'] == proof
        [ledger] = posted['tax']
        assert ledger['cumulative_special_deduction'] == Decimal('600')
        assert ledger['cumulative_income'] == draft['detail']['gross_pay'] and ledger['version'] == 1
        issue = await writer.post(task + '/issue-payslips', json={})
        assert issue.status_code == 200, issue.text
        assert issue.json()['issued'] == 1

        worker = await role_login(s, ['portal:access'], {})
        detail_id = posted['detail']['id']
        listing = await worker.get(f'{ROOT}/payroll/my/payslips')
        assert listing.status_code == 200, listing.text
        [slip] = listing.json()
        assert (slip['detail_id'], slip['period']) == (detail_id, period)
        own = await worker.get(f'{ROOT}/payroll/my/payslips/{detail_id}')
        assert own.status_code == 200, own.text
        own = own.json()
        management = await reviewer.get(f'{ROOT}/payroll/details/{detail_id}')
        assert management.status_code == 200, management.text
        assert management.json()['piecework_explanation'] == own['piecework_explanation']
        assert (Decimal(own['si_employee']), Decimal(own['hf_employee'])) == (Decimal('500'), Decimal('100'))
        assert Decimal(own['gross_pay']) == Decimal('14780')
        [piece] = [item for item in own['items'] if item['code'] == 'PIECE']
        assert Decimal(piece['amount']) == Decimal('55')
        assert own['piecework_explanation']['amount'] == '55.00'
        assert own['piecework_explanation']['lines'] == pending['lines']
        assert [row['start'] for row in own['salary_rate_explanation']['employment_terms']] == [str(day(1)), str(day(16))]
        assert (await worker.get(f'{PIECEWORK}/versions/{version_id}')).status_code == 403
        assert await piecework_detail(s, original_id, client=reviewer) == original | {'is_latest': False}
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(PayslipIssue).where(PayslipIssue.employee_id == s.eid))
            await db.execute(delete(LifecycleEvent).where(LifecycleEvent.employee_id == s.eid))
