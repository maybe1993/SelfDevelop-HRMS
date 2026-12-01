"""日报转入、员工申请与原额度在同一服务器隔离库核对。"""
from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models.attendance import AttendanceShift, DailyAttendance, LeaveQuota, LeaveRecord, LeaveType, OvertimeRule, PunchRecord, ShiftSchedule
from app.models.comp_credit import OvertimeLeaveCredit
from app.services.comp_credit import sync_daily_credits
from app.services.rule_versions import digest, reviewed_source
from tests.test_approval_completion import act, completion, requests_sample, sample  # noqa: F401
from tests.test_overtime_execution import action, values


async def kind(s, **settings):
    row = LeaveType(key='comp_abcdefghijklmnopqrs', name='调休', special_kind='compensatory',
                    min_unit='hour', allow_half_day=True, ot_type_scope='all', **settings)
    s.db.add(row)
    await s.db.flush()
    return row


async def credit(s, lt, day, minutes, ratio='1'):
    await s.db.refresh(lt)
    await s.db.refresh(s.people[0])
    basis = dict(pay_mode='compensatory', effective_minutes=minutes, comp_leave_type_id=lt.id,
                 compensatory_ratio=ratio, version_id=1, event_id=1, digest='a'*64, name='休息日')
    await sync_daily_credits(s.db, [(s.people[0].id, day, basis)], s.actor)
    await s.db.commit()


async def balance(s, day):
    r = await s.client.get('/api/v1/my/comp-leave-types', params={'on_date':str(day)})
    assert r.status_code == 200, r.text
    return Decimal(r.json()['items'][0]['remaining_amount'])


async def request(s, lt, day, start='09:00', end='09:30'):
    await s.db.refresh(lt)
    return (await s.create(detail={'leave_type':lt.key, 'start_date':str(day), 'end_date':str(day),
                                   'start_time':start, 'end_time':end}))[0]


@pytest.mark.asyncio
async def test_real_daily_calculation_repeats_and_locked_employee_keeps_original_credit(completion):
    s = completion
    lt = await kind(s)
    eid = s.people[0].id
    day = date(2026,11,1)
    shift = AttendanceShift(code='rest'+uuid4().hex[:12], name='休息班', start_minute=0, end_minute=0,
                            shift_kind='rest', standard_minutes=0)
    s.db.add(shift)
    await s.db.flush()
    schedule = await s.db.scalar(select(ShiftSchedule).where(ShiftSchedule.employee_id == eid, ShiftSchedule.work_date == day))
    schedule.shift_id = shift.id
    punches = []
    for side, minute in [('punch_in',540), ('punch_out',640)]:
        p = PunchRecord(employee_id=eid, work_date=day, punch_type=side, punch_minute=minute,
                        source_system='csv', external_id=uuid4().hex, content_hash='b'*64)
        punches.append(p)
        s.db.add(p)
    rule = OvertimeRule(code='co'+uuid4().hex[:12], name='休息日转调休', **values(
        scope_values=f'[{eid}]', rule_type='restday', ratio='2', compensatory_ratio='1.25',
        pay_mode='compensatory', min_minutes=0, step_minutes=1, round_minutes=1))
    s.db.add(rule)
    await s.db.commit()
    await s.db.refresh(rule)
    expected = digest(await reviewed_source(s.db, rule))
    created = await s.client.post('/api/v1/attendance/rule-versions', json={
        'source_id':rule.id, 'expected_digest':expected, 'effective_from':str(day), 'effective_to':str(day)})
    assert created.status_code == 201, created.text
    activated = await action(s, created.json(), 'enabled')
    assert activated.status_code == 200, activated.text
    req = {'employee_ids':[eid], 'start_date':str(day), 'end_date':str(day)}
    for _ in range(2):
        r = await s.client.post('/api/v1/attendance/calculate', json=req)
        assert r.status_code == 200, r.text
    q = await s.db.scalar(select(LeaveQuota).where(LeaveQuota.employee_id == eid, LeaveQuota.leave_type == lt.key))
    assert q and q.granted_days == Decimal('.260417')
    events = (await s.db.scalars(select(OvertimeLeaveCredit).where(OvertimeLeaveCredit.quota_id == q.id))).all()
    assert len(events) == 1 and events[0].change_minutes == 125
    daily = await s.db.scalar(select(DailyAttendance).where(DailyAttendance.employee_id==eid, DailyAttendance.work_date==day))
    assert daily.overtime_basis['pay_mode'] == 'compensatory' and daily.restday_ot_minutes == 100
    punches[1].punch_minute = 620
    await s.db.commit()
    r = await s.client.post('/api/v1/attendance/calculate',json=req)
    assert r.status_code == 200, r.text
    events = (await s.client.get(f'/api/v1/attendance/leave-quotas/{q.id}/overtime-credits')).json()['items']
    assert [Decimal(e['changed_minutes']) for e in events] == [-25,125]
    locked = await s.client.post('/api/v1/attendance/settings/period-locks',json={**req,'name':'休息日已核对','reason':'测试保护已确认调休'})
    assert locked.status_code == 201, locked.text
    repeated = await s.client.post('/api/v1/attendance/calculate',json=req)
    assert repeated.status_code == 200 and repeated.json()['computed_days'] == 0, repeated.text
    assert (await s.client.get(f'/api/v1/attendance/leave-quotas/{q.id}/overtime-credits')).json()['items'] == events


@pytest.mark.asyncio
async def test_credited_tail_timed_application_release_and_explicit_overdraft_limit(completion):
    s = completion
    lt = await kind(s, allow_overdraft=True, overdraft_limit=Decimal('.5'))
    await credit(s,lt,date(2026,10,31),35)
    first = await request(s,lt,date(2026,11,2))
    assert first.status_code == 201, first.text
    assert await balance(s,date(2026,11,2)) == Decimal('.083333')
    done = await act(s,first.json()['instance_id'])
    assert done.status_code == 200, done.text
    second = await request(s,lt,date(2026,11,3))
    assert second.status_code == 201, second.text
    assert await balance(s,date(2026,11,3)) == Decimal('-.416667')
    denied = await request(s,lt,date(2026,11,4))
    assert denied.status_code == 409 and '不足' in denied.text
    invalid = await request(s,lt,date(2026,11,4),end='09:15')
    assert invalid.status_code == 409 and '步长' in invalid.text
    withdrawn = await s.client.post('/api/v1/my/requests/'+str(second.json()['instance_id'])+'/withdraw',json={})
    assert withdrawn.status_code == 200, withdrawn.text
    assert await balance(s,date(2026,11,3)) == Decimal('.083333')
    await credit(s,lt,date(2026,10,31),10)
    assert await balance(s,date(2026,11,3)) == Decimal('-.333333')
    row = await s.db.scalar(select(LeaveRecord).where(LeaveRecord.approval_instance_id == first.json()['instance_id']))
    assert row.status == 'approved' and row.leave_type == lt.key


@pytest.mark.asyncio
async def test_cross_year_credits_expiry_and_already_reserved_application(completion):
    from app.services.comp_expiry_policy import expiry_date
    s = completion
    lt = await kind(s, expiry_months=1)
    assert expiry_date(lt,date(2028,1,31)) == date(2028,2,29)
    await credit(s,lt,date(2026,10,2),30)
    await credit(s,lt,date(2026,10,3),30)
    assert await balance(s,date(2026,11,2)) == 1
    reserved = await request(s,lt,date(2026,11,2))
    assert reserved.status_code == 201, reserved.text
    assert await balance(s,date(2026,11,3)) == Decimal('.5')
    assert await balance(s,date(2026,11,4)) == 0
    assert (await act(s,reserved.json()['instance_id'])).status_code == 200
    quota = await s.db.scalar(select(LeaveQuota).where(LeaveQuota.employee_id == s.people[0].id,
                                                       LeaveQuota.leave_type == lt.key))
    statement = await s.client.get(f'/api/v1/attendance/leave-quotas/{quota.id}/overtime-credits',
                                   params={'on_date':'2026-11-04'})
    assert statement.status_code == 200, statement.text
    assert Decimal(statement.json()['expired_unused_minutes']) == 30
    assert sum(Decimal(row['expired_unused_minutes']) for row in statement.json()['items']) == 30
    roster = await s.client.get('/api/v1/attendance/leave-quotas',
                                params={'year':2026, 'employee_id':s.people[0].id, 'on_date':'2026-11-04'})
    assert roster.status_code == 200, roster.text
    item = next(row for row in roster.json()['items'] if row['id'] == quota.id)
    assert item['remaining_amount'] == 0 and Decimal(item['expired_unused_minutes']) == 30
    assert Decimal(str(item['remaining_amount'])) == await balance(s,date(2026,11,4))
    lt.expiry_months=0
    await s.db.commit()
    await credit(s,lt,date(2026,12,31),90)
    assert await balance(s,date(2027,1,1)) == Decimal('1.5')
    assert await balance(s,date(2028,1,1)) == Decimal('1.5')


@pytest.mark.asyncio
async def test_legacy_duplicate_types_do_not_choose_or_create_another(completion):
    s=completion
    lt = await kind(s)
    original = await s.client.post('/api/v1/my/requests', json=s.body('compensatory'))
    assert original.status_code == 409 and '起止时间' in original.text
    another = await s.client.post('/api/v1/attendance/leave-types',json={'key':'another_comp','name':'旧重复调休',
                                                                       'special_kind':'compensatory'})
    assert another.status_code == 409, another.text
    s.db.add(LeaveType(key='legacy_comp',name='历史另一调休',special_kind='compensatory'))
    await s.db.commit()
    conflicted = await s.client.get('/api/v1/my/comp-leave-types')
    assert conflicted.status_code == 409 and '多项' in conflicted.text
    assert (await s.db.get(LeaveType,lt.id)).status == 'active'


@pytest.mark.asyncio
async def test_hr_changes_expiry_only_for_new_credits(completion):
    s = completion
    path = '/api/v1/attendance/leave-types'
    body = dict(key='comp_expiry_qa', name='调休', special_kind='compensatory',
                min_unit='hour', balance_unit='hour', balance_step=.5,
                comp_expiry_mode='year_end')
    response = await s.client.post(path, json=body)
    assert response.status_code == 201, response.text
    kind_id = response.json()['id']
    lt = await s.db.get(LeaveType, kind_id)
    await credit(s, lt, date(2026, 12, 25), 60)
    assert await balance(s, date(2026, 12, 31)) == 1
    assert await balance(s, date(2027, 1, 1)) == 0

    body.update(comp_expiry_mode='designated_month', expiry_months=24,
                comp_expiry_anchor_year=2028, comp_expiry_month=6)
    saved = await s.client.put(f'{path}/{kind_id}', json=body)
    assert saved.status_code == 200, saved.text
    await s.db.refresh(lt)
    await credit(s, lt, date(2026, 12, 26), 90)
    assert await balance(s, date(2026, 12, 31)) == Decimal('2.5')
    assert await balance(s, date(2027, 1, 1)) == Decimal('1.5')
    assert await balance(s, date(2028, 6, 30)) == Decimal('1.5')
    assert await balance(s, date(2028, 7, 1)) == 0

    body.update(comp_expiry_mode='period_end', expiry_months=25)
    denied = await s.client.put(f'{path}/{kind_id}', json=body)
    assert denied.status_code == 404 and '24' in denied.text
    body.update(special_kind='normal', expiry_months=0)
    denied = await s.client.put(f'{path}/{kind_id}', json=body)
    assert denied.status_code == 404 and '转入记录' in denied.text
    assert await balance(s, date(2028, 6, 30)) == Decimal('1.5')


@pytest.mark.asyncio
@pytest.mark.parametrize('locked_mode', ['ot_pay', 'compensatory', 'unknown'])
async def test_locked_payroll_does_not_switch_between_cash_and_comp_leave(completion, locked_mode):
    from app.models.payroll import PayrollDetail
    s = completion
    lt = await kind(s)
    day = date(2026,1,11)
    eid = s.people[0].id
    detail = await s.db.scalar(select(PayrollDetail).where(PayrollDetail.employee_id==eid,PayrollDetail.period=='2026-01'))
    assert detail is not None
    if locked_mode == 'compensatory':
        detail.salary_rate_basis={'overtime_days':[], 'segments':[{'workday_ot':0,'restday_ot':0,'holiday_ot':0}]}
        await s.db.commit()
        await credit(s,lt,day,60)
    detail.salary_rate_basis=({'overtime_days':[{'day':str(day),'scene':'restday','pay_mode':locked_mode,'effective_minutes':60}],
                               'segments':[{'workday_ot':0,'restday_ot':60 if locked_mode=='ot_pay' else 0,'holiday_ot':0}]}
                               if locked_mode != 'unknown' else None)
    await s.db.commit()
    from app.services.payroll_overtime_compensation import locked_day_compensations
    proof = await locked_day_compensations(s.db, [(eid,day)])
    assert [item['pay_mode'] for item in proof[eid,day]] == [locked_mode]
    net=detail.net_pay
    with pytest.raises(ValueError, match='工资已锁定'):
        if locked_mode == 'compensatory':
            await sync_daily_credits(s.db, [(eid, day, {'pay_mode':'ot_pay','effective_minutes':60})], s.actor)
        else:
            await credit(s,lt,day,60)
    assert await balance(s,day) == (1 if locked_mode == 'compensatory' else 0)
    await s.db.refresh(detail)
    assert detail.net_pay==net and detail.status=='locked'


@pytest.mark.asyncio
async def test_later_credit_covers_prior_overdraft_and_only_unused_minutes_expire(completion):
    s = completion
    lt = await kind(s, expiry_months=1, allow_overdraft=True, overdraft_limit=Decimal('1'))
    response = await request(s,lt,date(2026,11,2))
    assert response.status_code == 201, response.text
    assert (await act(s,response.json()['instance_id'])).status_code == 200
    assert await balance(s,date(2026,11,2)) == Decimal('-.5')
    await credit(s,lt,date(2026,11,3),60)
    assert await balance(s,date(2026,12,3)) == Decimal('.5')
    assert await balance(s,date(2026,12,4)) == 0
    q = await s.db.scalar(select(LeaveQuota).where(LeaveQuota.employee_id==s.people[0].id, LeaveQuota.leave_type==lt.key))
    history = await s.client.get(f'/api/v1/attendance/leave-quotas/{q.id}/overtime-credits',
                                 params={'on_date':'2026-12-04'})
    assert history.status_code == 200, history.text
    assert Decimal(history.json()['expired_unused_minutes']) == 30
