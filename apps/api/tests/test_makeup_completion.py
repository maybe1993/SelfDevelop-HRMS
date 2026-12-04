"""双日期补卡只在可信审批最终通过后生成打卡。"""
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.models.approval import FlowInstance, FlowTemplate, FlowTemplateVersion
from app.models.attendance import AttendanceGroup, AttendancePeriod, AttendanceShift, DailyAttendance, MakeupRule, PunchRecord, ShiftSchedule
from app.models.group_timezone_history import AttendanceGroupTimezoneHistory
from app.models.punch_source_time import PunchSourceTimeVersion
from app.services import makeup_completion
from app.services.day_policy_rules import DEFAULTS
from app.services.makeup_completion import (
    SOURCE, check_submission_deadline, complete_makeup, current_period_window, monthly_count_window,
    period_for_employee,
)
from tests.test_approval_completion import act, completion
from tests.test_day_policies import BASE, enable
from tests.test_hs01_scope import sample
from tests.test_request_contract import requests_sample
from tests.portal_cookie_fixtures import login_existing_portal_user


async def overseas_basis(case, effective):
    employee = case.people[0].id
    group = AttendanceGroup(name=case.prefix + 'ny', timezone='America/New_York',
                            scope_type='employee', scope_values=f'[{employee}]')
    policy = PunchSourceTimeVersion(source_system='device-demo', time_mode='explicit_offset', created_by_user_id=case.actor)
    case.db.add_all([group, policy])
    await case.db.flush()
    history = AttendanceGroupTimezoneHistory(employee_id=employee, group_id=group.id, group_name=group.name,
        timezone=group.timezone, effective_date=effective, scope_snapshot={'scope_values': [employee]},
        created_by=case.actor)
    case.db.add(history)
    await case.db.flush()
    return history, policy


def device_time(day, history, policy, value):
    from app.services.punch_time import normalize_punch_time
    return normalize_punch_time(work_date=day, source_time=value, policy=policy, group_timezone=history).record_fields()


def test_makeup_count_window_clamps_short_month_and_crosses_year():
    assert monthly_count_window(date(2026, 1, 1), 15) == (date(2025, 12, 15), date(2026, 1, 15))
    assert monthly_count_window(date(2026, 2, 27), 31) == (date(2026, 1, 31), date(2026, 2, 28))
    assert monthly_count_window(date(2026, 2, 28), 31) == (date(2026, 2, 28), date(2026, 3, 31))
    assert monthly_count_window(date(2028, 2, 29), 31) == (date(2028, 2, 29), date(2028, 3, 31))


def test_makeup_next_month_deadline_includes_last_day():
    rule = SimpleNamespace(deadline_mode='next_month_n_day', next_month_deadline_day=31)
    check_submission_deadline(rule, date(2026, 1, 31), date(2026, 2, 28))
    with pytest.raises(ValueError, match='2026-02-28'):
        check_submission_deadline(rule, date(2026, 1, 31), date(2026, 3, 1))
    check_submission_deadline(rule, date(2026, 12, 31), date(2027, 1, 31))
    rule.next_month_deadline_day = None
    with pytest.raises(ValueError, match='设置补卡截止日'):
        check_submission_deadline(rule, date(2026, 12, 31), date(2027, 1, 1))


def test_current_period_window_follows_submission_date():
    period = SimpleNamespace(start_day=11, end_day=41, cross_month=True)
    assert current_period_window(period, date(2027, 1, 10)) == (date(2026, 12, 11), date(2027, 1, 10))
    assert current_period_window(period, date(2027, 1, 11)) == (date(2027, 1, 11), date(2027, 2, 10))
    period = SimpleNamespace(start_day=31, end_day=61, cross_month=True)
    with pytest.raises(ValueError, match='重叠'):
        current_period_window(period, date(2026, 2, 28))
    period = SimpleNamespace(start_day=11, end_day=20, cross_month=False)
    with pytest.raises(ValueError, match='提交日不在'):
        current_period_window(period, date(2026, 2, 21))


def test_current_period_prefers_unique_match_and_respects_exclusions():
    employee = SimpleNamespace(id=3, department_id=1, position_id=2)
    default = SimpleNamespace(scope_type='all', is_default=True, exclude_employee_ids=None)
    department = SimpleNamespace(scope_type='department', scope_values='[1]', is_default=False,
                                 exclude_employee_ids=None)
    position = SimpleNamespace(scope_type='position', scope_values='[2]', is_default=False,
                               exclude_employee_ids=None)
    assert period_for_employee([default, department], employee) is department
    with pytest.raises(ValueError, match='多个适用'):
        period_for_employee([default, department, position], employee)
    department.exclude_employee_ids = '[3]'
    assert period_for_employee([default, department], employee) is default
    with pytest.raises(ValueError, match='请先设置'):
        period_for_employee([department], employee)


@pytest.mark.asyncio
@pytest.mark.parametrize('change', [None, 'overseas', 'historical_pending', 'historical_approved',
                                    'paused', 'existing_card', 'legacy', 'locked', 'period_replaced'])
async def test_approval_uses_explicit_target_and_preserves_existing_cards(completion, change, monkeypatch):
    from app.api.deps import get_current_principal
    from app.main import app
    from app.models.system import User
    from app.services.permissions import Principal

    capture = makeup_completion.capture_target

    async def capture_with_fixed_submission(db, inst):
        inst.created_at = datetime(2026, 11, 6, 4, tzinfo=timezone.utc)
        await capture(db, inst)

    monkeypatch.setattr(makeup_completion, 'capture_target', capture_with_fixed_submission)
    s = completion
    employee = s.people[0].id
    day = date(2026, 11, 2)
    reviewer = User(username=s.prefix + '-reviewer', password_hash='unused', status='active')
    s.db.add(reviewer)
    await s.db.flush()
    reviewer_id = reviewer.id
    template = (await s.db.execute(select(FlowTemplateVersion).join(
        FlowTemplate, FlowTemplateVersion.template_id == FlowTemplate.id).where(
        FlowTemplate.business_type == 'makeup'))).scalar_one()
    template.definition = {'nodes': [
        {'id': 'review', 'type': 'approval', 'approver_rule': {'type': 'specified_user', 'user_ids': [reviewer_id]}},
        {'id': 'end', 'type': 'end'}], 'config': {'auto_pass_same_person': False}}
    shift = (await s.db.execute(select(AttendanceShift).join(ShiftSchedule).where(
        ShiftSchedule.employee_id == employee, ShiftSchedule.work_date == day))).scalar_one()
    shift.start_minute, shift.end_minute, shift.end_day_offset = 1320, 360, 1
    shift.break_start_minute, shift.break_end_minute = 180, 210
    use_period = change == 'period_replaced'
    period = AttendancePeriod(name='合成补卡考勤周期', scope_type='all')
    if use_period:
        s.db.add(period)
    s.db.add(MakeupRule(name='合成缺卡规则', is_default=True, allowed_types='缺卡',
                        monthly_limit=1, monthly_limit_start_day=2,
                        deadline_mode='current_month' if use_period else 'next_month_n_day',
                        next_month_deadline_day=15))
    fields = {}
    if change == 'overseas':
        history, policy = await overseas_basis(s, day)
        fields = device_time(day, history, policy, '2026-11-02T22:00:00-05:00')
    s.db.add(PunchRecord(employee_id=employee, work_date=day, punch_type='punch_in', punch_minute=1320,
                         source_system='device-demo' if fields else 'synthetic',
                         external_id='start', content_hash='a'*64, **fields))
    await s.db.commit()
    saved = await s.client.post(BASE, json=dict(
        DEFAULTS, name='合成排班日补卡', scenario='makeup', method='schedule_day', scope_type='employee',
        scope_values=[employee], effective_from=str(day), effective_to=str(day)))
    assert saved.status_code == 201, saved.text
    enabled = await enable(s, saved.json())
    assert enabled.status_code == 200, enabled.text
    body = s.body('makeup')
    body['detail'] = {'date': '2026-11-03', 'time': '06:00', 'punch_type': 'punch_out'}
    if change != 'legacy':
        body['detail']['work_date'] = str(day)
    response = await s.client.post('/api/v1/my/requests', json=body)
    assert response.status_code == 201 and response.json()['status'] == 'pending', response.text
    iid = response.json()['instance_id']
    if change == 'historical_pending':
        await overseas_basis(s, day)
        await s.db.commit()
    if change == 'paused':
        stopped = await enable(s, enabled.json(), 'stopped')
        assert stopped.status_code == 200, stopped.text
    if change == 'existing_card':
        s.db.add(PunchRecord(employee_id=employee, work_date=day, punch_type='punch_out', punch_minute=1790,
                             source_system='synthetic', external_id='manual', content_hash='b'*64,
                             manually_corrected=True))
        await s.db.commit()
    if change == 'locked':
        s.db.add(AttendancePeriod(name='合成锁定周期', locked=True, scope_type='all'))
        await s.db.commit()
    if use_period:
        inst = await s.db.get(FlowInstance, iid)
        assert inst.form_snapshot['_makeup_target']['period']['id'] == period.id
        period.status = 'inactive'
        s.db.add(AttendancePeriod(name='同日期新考勤周期', scope_type='all'))
        await s.db.commit()
    assert not (await s.db.execute(select(PunchRecord).where(PunchRecord.source_system == SOURCE))).scalars().all()
    with monkeypatch.context() as approval:
        approval.setitem(app.dependency_overrides, get_current_principal, lambda: Principal(
            reviewer_id, 'isolated-reviewer', None, frozenset({'portal:access'}),
            is_super=True, scopes=(('company', frozenset()),)))
        await login_existing_portal_user(s, reviewer, actor_id=reviewer_id, employee_id=None)
        result = await act(s, iid)
    await login_existing_portal_user(s, s.user, actor_id=s.actor, employee_id=employee)
    inst = await s.db.get(FlowInstance, iid, populate_existing=True)
    cards = (await s.db.execute(select(PunchRecord).order_by(PunchRecord.id))).scalars().all()
    if change not in (None, 'overseas', 'historical_approved'):
        assert result.status_code == 409 and inst.status == 'pending', result.text
        if use_period:
            assert '考勤周期' in result.text
        if change == 'historical_pending':
            assert '重新提交' in result.text and '原申请' in result.text
        assert [(r.punch_type, r.punch_minute) for r in cards] == (
            [('punch_in', 1320), ('punch_out', 1790)] if change == 'existing_card' else [('punch_in', 1320)])
        return
    assert result.status_code == 200 and inst.status == 'approved', result.text
    assert len(cards) == 2
    assert (cards[1].work_date, cards[1].punch_minute, cards[1].source_system, cards[1].manually_corrected) == (
        day, 1800, SOURCE, True)
    if change == 'overseas':
        proof = inst.form_snapshot['_makeup_target']['actual_times']['punch_out']
        assert proof['occurred_at'] == '2026-11-03T11:00:00+00:00'
        assert cards[1].occurred_at == datetime(2026, 11, 3, 11, tzinfo=timezone.utc)
        assert cards[1].source_time_policy_id is None and cards[1].import_batch_id is None
        assert cards[1].group_timezone_history_id == history.id
    assert (await complete_makeup(s.db, inst)).id == cards[1].id
    body = {'employee_ids': [employee], 'start_date': str(day), 'end_date': str(day)}
    if change == 'historical_approved':
        # 事后登记时区不能给已经批准但没有实际时刻依据的旧卡补造 UTC。
        await overseas_basis(s, day)
        await s.db.commit()
        calculated = await s.client.post('/api/v1/attendance/calculate', json=body)
        assert calculated.status_code == 404 and '旧审批补卡没有当时核对的时区和时刻' in calculated.text
        old = await s.db.get(PunchRecord, cards[1].id, populate_existing=True)
        assert old.occurred_at is None and old.makeup_revocation is None
        return
    calculated = await s.client.post('/api/v1/attendance/calculate', json=body)
    assert calculated.status_code == 200, calculated.text
    daily = (await s.db.execute(select(DailyAttendance).where(
        DailyAttendance.employee_id == employee, DailyAttendance.work_date == day))).scalar_one()
    assert daily.actual_minutes == 450 and not daily.is_missing_punch
    record_id, original_id, punch_id = daily.id, cards[0].id, cards[1].id
    path = f'/api/v1/attendance/punch-records/{punch_id}/revoke-makeup'
    original = await s.client.post(f'/api/v1/attendance/punch-records/{original_id}/revoke-makeup',
                                   json={'reason': '普通卡不可撤销'})
    assert original.status_code == 404
    locked = AttendancePeriod(name='撤销锁定周期', locked=True, scope_type='all')
    s.db.add(locked)
    await s.db.commit()
    denied = await s.client.post(path, json={'reason': '锁定期间不可撤销'})
    assert denied.status_code == 404 and '锁定' in denied.text
    await s.db.refresh(locked)
    locked.locked = False
    await s.db.commit()
    revoked = await s.client.post(path, json={'reason': '复核实际打卡时间有误'})
    assert revoked.status_code == 200 and not revoked.json()['idempotent'], revoked.text
    repeat = await s.client.post(path, json={'reason': '重复请求不得覆盖原原因'})
    assert repeat.status_code == 200 and repeat.json()['idempotent'], repeat.text
    detail = (await s.client.get(f'/api/v1/attendance/records/{record_id}/detail')).json()
    assert detail['record']['needs_recalculation']
    assert detail['punches'][1]['revoke_reason'] == '复核实际打卡时间有误'
    assert not detail['punches'][1]['can_revoke']
    requests = (await s.client.get('/api/v1/my/requests')).json()
    assert requests[0]['status'] == 'approved' and requests[0]['makeup_revoked']
    refreshed = await s.client.post('/api/v1/attendance/calculate', json=body)
    assert refreshed.status_code == 200, refreshed.text
    daily = await s.db.get(DailyAttendance, record_id, populate_existing=True)
    assert daily.is_missing_punch and daily.actual_minutes == 0
    assert (await s.db.get(PunchRecord, punch_id, populate_existing=True)).makeup_revocation['actor_id'] == s.actor
    # 撤销保留原批准计次；同一周期无法以新申请绕过月上限。
    repeat_body = s.body('makeup')
    repeat_body['detail'] = {'work_date': str(day), 'date': '2026-11-03',
                             'time': '06:00', 'punch_type': 'punch_out'}
    denied = await s.client.post('/api/v1/my/requests', json=repeat_body)
    assert denied.status_code == 409 and '计次周期已达到补卡次数上限' in denied.text


@pytest.mark.asyncio
async def test_makeup_hints_only_show_fresh_own_rows_in_window(completion, monkeypatch):
    from app.services import attendance_inputs

    s = completion
    today = datetime.now(makeup_completion.SHANGHAI).date()
    yesterday = today - timedelta(days=1)
    employee, other = s.people[0].id, s.people[3].id
    rule = MakeupRule(name='补卡提示', is_default=True, hint_mode='recent_days', hint_recent_days=1)
    s.db.add(rule)
    s.db.add_all([
        DailyAttendance(employee_id=employee, work_date=yesterday, basis_event_id=0,
                        input_signature='fresh', late_minutes=7),
        DailyAttendance(employee_id=employee, work_date=today, is_missing_punch=True),
        DailyAttendance(employee_id=other, work_date=yesterday, basis_event_id=0,
                        input_signature='fresh', late_minutes=99),
        DailyAttendance(employee_id=employee, work_date=today - timedelta(days=2), basis_event_id=0,
                        input_signature='fresh', late_minutes=88),
    ])
    await s.db.commit()

    async def current_inputs(db, ids, start, end, *, with_assignments=False, with_outing=False, with_trip=False, with_exempt=False, with_public=False):
        assert ids == [employee] and (start, end) == (yesterday, today)
        assert with_assignments
        result = ({(employee, yesterday): 'fresh'}, {}, {})
        if with_public:return (*result, {}, {}, {}, {})
        if with_exempt:return (*result, {}, {}, {})
        return (*result, {}, {}) if with_trip else (*result, {}) if with_outing else result

    monkeypatch.setattr(attendance_inputs, 'signatures', current_inputs)
    result = await s.client.get(f'/api/v1/my/makeup-hints?employee_id={other}')
    assert result.status_code == 200, result.text
    assert result.json() == {
        'visible': True, 'start': str(yesterday), 'end': str(today), 'pending': True,
        'days': [{'work_date': str(yesterday), 'missing_punch': False,
                  'late_minutes': 7, 'early_leave_minutes': 0}],
    }
    await s.db.refresh(rule)
    rule.hint_mode = 'none'
    await s.db.commit()
    assert (await s.client.get('/api/v1/my/makeup-hints')).json() == {'visible': False, 'days': []}


@pytest.mark.asyncio
@pytest.mark.parametrize('repeated', [False, True])
async def test_both_missing_punches_apply_and_revoke_as_one(completion, monkeypatch, repeated):
    from app.api.deps import get_current_principal
    from app.main import app
    from app.models.system import User
    from app.services.permissions import Principal

    s = completion
    employee = s.people[0].id
    day = date(2026, 11, 1 if repeated else 2)
    reviewer = User(username=s.prefix + '-reviewer', password_hash='unused', status='active')
    s.db.add(reviewer)
    await s.db.flush()
    reviewer_id = reviewer.id
    template = (await s.db.execute(select(FlowTemplateVersion).join(
        FlowTemplate, FlowTemplateVersion.template_id == FlowTemplate.id).where(
        FlowTemplate.business_type == 'makeup'))).scalar_one()
    template.definition = {'nodes': [
        {'id': 'review', 'type': 'approval', 'approver_rule': {'type': 'specified_user', 'user_ids': [reviewer_id]}},
        {'id': 'end', 'type': 'end'}], 'config': {'auto_pass_same_person': False}}
    shift = (await s.db.execute(select(AttendanceShift).join(ShiftSchedule).where(
        ShiftSchedule.employee_id == employee, ShiftSchedule.work_date == day))).scalar_one()
    if repeated:
        shift.start_minute, shift.end_minute, shift.end_day_offset = 0, 240, 0
        shift.break_start_minute = shift.break_end_minute = None
        s.db.add(ShiftSchedule(employee_id=employee, work_date=date(2026, 10, 31), shift_id=shift.id))
        history, _ = await overseas_basis(s, date(2026, 3, 1))
    else:
        shift.start_minute, shift.end_minute, shift.end_day_offset = 1320, 360, 1
        shift.break_start_minute, shift.break_end_minute = 180, 210
    rule = MakeupRule(name='双侧补卡规则', is_default=True, daily_limit=1)
    s.db.add(rule)
    await s.db.commit()
    saved = await s.client.post(BASE, json=dict(
        DEFAULTS, name='双侧排班日补卡', scenario='makeup', method='schedule_day',
        scope_type='employee', scope_values=[employee], effective_from=str(day), effective_to=str(day)))
    assert saved.status_code == 201, saved.text
    enabled = await enable(s, saved.json())
    assert enabled.status_code == 200, enabled.text

    body = s.body('makeup')
    body['detail'] = {'work_date': str(day), 'date': str(day), 'time': '22:00', 'punch_type': 'punch_in',
                      'out_date': '2026-11-03', 'out_time': '06:00'}
    path = '/api/v1/my/requests'
    if repeated:
        options = await s.client.get('/api/v1/my/makeup-time-options', params={
            'work_date': str(day), 'actual_date': str(day), 'time': '01:30'})
        assert options.status_code == 200 and options.json()['status'] == 'repeated'
        assert options.json()['options'] == [
            {'value': 'first', 'local_time': '2026-11-01T01:30-04:00'},
            {'value': 'second', 'local_time': '2026-11-01T01:30-05:00'},
        ]
        nonexistent = s.body('makeup')
        nonexistent['detail'] = {'work_date':'2026-03-08', 'date':'2026-03-08', 'time':'02:30', 'punch_type':'punch_in'}
        denied = await s.client.post(path, json=nonexistent)
        assert denied.status_code == 409 and '跳过了这个时刻' in denied.text
        missing_choice = s.body('makeup')
        missing_choice['detail'] = {'work_date':str(day), 'date':str(day), 'time':'01:30', 'punch_type':'punch_in'}
        denied = await s.client.post(path, json=missing_choice)
        assert denied.status_code == 409 and '请选择第一次或第二次' in denied.text
        body['detail'].update(time='01:30', time_occurrence='first', out_date=str(day), out_time='01:30',
                              out_time_occurrence='second')
    denied = await s.client.post(path, json=body)
    assert denied.status_code == 409 and '未开启' in denied.text
    await s.db.refresh(rule)
    rule.allow_both_punches = True
    await s.db.commit()
    denied = await s.client.post(path, json=body)
    assert denied.status_code == 409 and '次数上限' in denied.text
    await s.db.refresh(rule)
    rule.daily_limit = 2
    await s.db.commit()
    submitted = await s.client.post(path, json=body)
    assert submitted.status_code == 201 and submitted.json()['status'] == 'pending', submitted.text
    iid = submitted.json()['instance_id']
    inst = await s.db.get(FlowInstance, iid)
    from app.services.approval_completion import CompletionError
    with pytest.raises(CompletionError, match='申请人以外'):
        await complete_makeup(s.db, inst)
    assert not (await s.db.execute(select(PunchRecord).where(PunchRecord.source_system == SOURCE))).scalars().all()

    monkeypatch.setitem(app.dependency_overrides, get_current_principal, lambda: Principal(
        reviewer_id, 'isolated-reviewer', None, frozenset({'portal:access'}),
        is_super=True, scopes=(('company', frozenset()),)))
    await login_existing_portal_user(s,reviewer,actor_id=reviewer_id,employee_id=None)
    result = await act(s, iid)
    assert result.status_code == 200 and result.json()['status'] == 'approved', result.text
    cards = (await s.db.execute(select(PunchRecord).where(
        PunchRecord.source_system == SOURCE).order_by(PunchRecord.punch_type))).scalars().all()
    assert [(c.work_date, c.punch_minute) for c in cards] == ([(day, 90), (day, 90)] if repeated else [(day, 1320), (day, 1800)])
    if repeated:
        assert [c.occurred_at for c in cards] == [datetime(2026, 11, 1, hour, 30, tzinfo=timezone.utc) for hour in (5, 6)]
        assert all(c.group_timezone_history_id == history.id and c.source_time_policy_id is None for c in cards)
        calculated = await s.client.post('/api/v1/attendance/calculate', json={
            'employee_ids': [employee], 'start_date': str(day), 'end_date': str(day)})
        assert calculated.status_code == 200, calculated.text
        daily = await s.db.scalar(select(DailyAttendance).where(DailyAttendance.employee_id == employee,
                                                               DailyAttendance.work_date == day))
        assert daily.actual_minutes == 60
    out_id, in_id = cards[1].id, cards[0].id
    revoked = await s.client.post(f'/api/v1/attendance/punch-records/{out_id}/revoke-makeup',
                                  json={'reason': '同单撤销'})
    assert revoked.status_code == 200, revoked.text
    repeated = await s.client.post(f'/api/v1/attendance/punch-records/{in_id}/revoke-makeup',
                                    json={'reason': '不能覆盖首次原因'})
    assert repeated.status_code == 200 and repeated.json()['idempotent'], repeated.text
    for card in cards:
        await s.db.refresh(card)
        assert card.makeup_revocation['reason'] == '同单撤销'


@pytest.mark.asyncio
@pytest.mark.parametrize('overseas', [False, True])
async def test_device_correction_replaces_and_restores_original(completion, monkeypatch, overseas):
    from app.api.deps import get_current_principal
    from app.main import app
    from app.models.system import User
    from app.models.attendance import AttendanceImportBatch
    from app.services.permissions import Principal

    s = completion
    employee = s.people[0].id
    day = date(2026, 11, 2)
    reviewer = User(username=s.prefix + '-reviewer', password_hash='unused', status='active')
    s.db.add(reviewer)
    await s.db.flush()
    reviewer_id = reviewer.id
    template = (await s.db.execute(select(FlowTemplateVersion).join(
        FlowTemplate, FlowTemplateVersion.template_id == FlowTemplate.id).where(
        FlowTemplate.business_type == 'makeup'))).scalar_one()
    template.definition = {'nodes': [
        {'id': 'review', 'type': 'approval', 'approver_rule': {'type': 'specified_user', 'user_ids': [reviewer_id]}},
        {'id': 'end', 'type': 'end'}], 'config': {'auto_pass_same_person': False}}
    shift = (await s.db.execute(select(AttendanceShift).join(ShiftSchedule).where(
        ShiftSchedule.employee_id == employee, ShiftSchedule.work_date == day))).scalar_one()
    shift.start_minute, shift.end_minute, shift.end_day_offset = 1320, 360, 1
    shift.break_start_minute, shift.break_end_minute = 180, 210
    rule = MakeupRule(name='打卡更正规则', is_default=True, daily_limit=1, allow_punch_correction=True)
    batch = AttendanceImportBatch(batch_no='device-correction', source_system='device-demo')
    s.db.add_all([rule, batch])
    await s.db.flush()
    card_in, card_out = {}, {}
    if overseas:
        history, policy = await overseas_basis(s, day)
        card_in = device_time(day, history, policy, '2026-11-02T22:30:00-05:00')
        card_out = device_time(day, history, policy, '2026-11-03T06:00:00-05:00')
    original = PunchRecord(employee_id=employee, work_date=day, punch_type='punch_in', punch_minute=1350,
                           source_system='device-demo', external_id='original', content_hash='a' * 64,
                           import_batch_id=batch.id, **card_in)
    s.db.add_all([original, PunchRecord(employee_id=employee, work_date=day,
                  punch_type='punch_out', punch_minute=1800, source_system='device-demo',
                  external_id='out', content_hash='b' * 64, import_batch_id=batch.id, **card_out)])
    await s.db.commit()
    original_id = original.id
    saved = await s.client.post(BASE, json=dict(
        DEFAULTS, name='双侧排班日补卡', scenario='makeup', method='schedule_day',
        scope_type='employee', scope_values=[employee], effective_from=str(day), effective_to=str(day)))
    assert saved.status_code == 201, saved.text
    enabled = await enable(s, saved.json())
    assert enabled.status_code == 200, enabled.text

    body = s.body('makeup')
    body['detail'] = {'work_date': str(day), 'date': str(day), 'time': '22:00', 'punch_type': 'punch_in',
                      'correct_existing': True, 'note': '设备时间有误'}
    path = '/api/v1/my/requests'
    denied = await s.client.post(path, json=body)
    assert denied.status_code == 409 and '核对来源' in denied.text
    await s.db.refresh(batch)
    batch.authenticated_device = True
    await s.db.commit()
    submitted = await s.client.post(path, json=body)
    assert submitted.status_code == 201 and submitted.json()['status'] == 'pending', submitted.text
    iid = submitted.json()['instance_id']
    inst = await s.db.get(FlowInstance, iid)
    from app.services.approval_completion import CompletionError
    with pytest.raises(CompletionError, match='申请人以外'):
        await complete_makeup(s.db, inst)
    assert not (await s.db.execute(select(PunchRecord).where(PunchRecord.source_system == SOURCE))).scalars().all()

    monkeypatch.setitem(app.dependency_overrides, get_current_principal, lambda: Principal(
        reviewer_id, 'isolated-reviewer', None, frozenset({'portal:access'}),
        is_super=True, scopes=(('company', frozenset()),)))
    await login_existing_portal_user(s,reviewer,actor_id=reviewer_id,employee_id=None)
    result = await act(s, iid)
    assert result.status_code == 200 and result.json()['status'] == 'approved', result.text
    corrected = (await s.db.execute(select(PunchRecord).where(PunchRecord.source_system == SOURCE))).scalar_one()
    corrected_id = corrected.id
    if overseas:
        assert corrected.occurred_at == datetime(2026, 11, 3, 3, tzinfo=timezone.utc)
        assert corrected.source_time_policy_id is None and corrected.import_batch_id is None
    calculated = await s.client.post('/api/v1/attendance/calculate', json={
        'employee_ids': [employee], 'start_date': str(day), 'end_date': str(day),
    })
    assert calculated.status_code == 200, calculated.text
    daily = await s.db.scalar(select(DailyAttendance).where(
        DailyAttendance.employee_id == employee, DailyAttendance.work_date == day))
    assert daily.actual_minutes == 450
    report = await s.client.get(f'/api/v1/attendance/records/{daily.id}/detail')
    assert report.status_code == 200, report.text
    assert [(p['time'], p['replaced']) for p in report.json()['punches']] == [
        ('22:00', False), ('22:30', True), ('次日 06:00', False),
    ]
    await s.db.refresh(original)
    assert (original.punch_minute, original.replacement_punch_id) == (1350, corrected_id)
    assert [p.punch_minute for p in (await s.db.execute(select(PunchRecord).where(
        PunchRecord.work_date == day, PunchRecord.effective()).order_by(PunchRecord.punch_minute))).scalars()] == [1320, 1800]

    revoked = await s.client.post(f'/api/v1/attendance/punch-records/{corrected_id}/revoke-makeup',
                                  json={'reason': '恢复原设备卡'})
    assert revoked.status_code == 200, revoked.text
    original = await s.db.get(PunchRecord, original_id, populate_existing=True)
    assert (original.punch_minute, original.replacement_punch_id) == (1350, None)
    assert [p.punch_minute for p in (await s.db.execute(select(PunchRecord).where(
        PunchRecord.work_date == day, PunchRecord.effective()).order_by(PunchRecord.punch_minute))).scalars()] == [1350, 1800]
