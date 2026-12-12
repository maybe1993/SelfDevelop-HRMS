"""PAY-03 服务器隔离用例，同人同月的真实申请、考勤锁定、算薪及站内工资条。"""

from copy import deepcopy
from datetime import date
from decimal import Decimal as D
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.api.deps import get_current_principal
from app.main import app
from app.models.approval import (
    ApprovalBusinessEffect, FlowActionLog, FlowInstance, FlowNodeInstance, FlowTemplate, FlowTemplateVersion,
    OvertimeApprovalEffect, PublicOutingApprovalEffect,
)
from app.models.attendance import DailyAttendance, LeaveRecord, MakeupRule, OutingRule, OvertimeRule, PunchRecord, ShiftSchedule
from app.models.payroll import PayrollDetail, SalaryItem
from app.models.system import Permission, Role, RolePermission, User, UserRole
from app.services.approval_visibility import APPROVAL_CODES
from app.services.attendance_closing_execution import source_state
from app.services.makeup_completion import SOURCE
from app.services.public_outing_versions import digest as public_digest, snapshot as public_snapshot
from app.services.rule_versions import digest, snapshot
from tests.portal_cookie_fixtures import login_existing_portal_user
from tests.test_exempt_execution import enabled
from tests.test_exempt_payroll import completion, detail, execution, full, good, preview_sample, public, requests_sample, sample, wage
from tests.test_overtime_execution import action as overtime_action, values as overtime_values
from tests.test_public_dual_exempt_cross_month import activate
from tests.test_public_exempt_cross_month import day_plan, unchanged_business


PERIOD = '2026-11'
PUBLIC_DAY = date(2026, 11, 2)
MAKEUP_DAY = date(2026, 11, 3)
MONTH = {'start_date': '2026-11-01', 'end_date': '2026-11-30'}
LOCKS = '/api/v1/attendance/settings/period-locks'
PAYROLL = '/api/v1/payroll'
PAYS = PAYROLL + '/my/payslips'
MANAGER_GRANTS = {
    'attendance:read', 'attendance:write', 'attendance:calculate', 'attendance:overtime_rule_manage',
    'payroll:read', 'payroll:calculate', 'payroll:lock', 'payroll:issue_payslip',
}
EXPECTED_GROSS = D(5910)


async def actor(s, suffix, employee_id, permissions, fields, scope):
    role = Role(code=s.prefix + suffix, name='PAY-03 合成角色', data_scope_type=scope,
                is_super=False, status='active', field_visibility=fields)
    user = User(username=s.prefix + suffix, employee_id=employee_id, password_hash='unused', status='active')
    s.db.add_all([role, user])
    grants = {row.code: row for row in (await s.db.scalars(
        select(Permission).where(Permission.code.in_(permissions)),
    )).all()}
    from app.api.rbac import PERMISSION_CATALOG
    catalog = {row['code']: row for row in PERMISSION_CATALOG}
    for code in sorted(set(permissions) - set(grants)):
        grants[code] = Permission(code=code, name=catalog[code]['name'], module=code.split(':')[0])
        s.db.add(grants[code])
    assert set(grants) == set(permissions)
    await s.db.flush()
    s.db.add_all([RolePermission(role_id=role.id, permission_id=grants[code].id) for code in permissions])
    s.db.add(UserRole(user_id=user.id, role_id=role.id))
    await s.db.flush()
    return user, user.id, employee_id, permissions


async def sign_in(s, identity):
    user, uid, employee_id, grants = identity
    previous = s.client.cookies.get('session_id')
    assert get_current_principal not in app.dependency_overrides
    await login_existing_portal_user(s, user, actor_id=uid, employee_id=employee_id)
    assert s.client.cookies.get('session_id') != previous
    me = good(await s.client.get('/api/v1/auth/me'))
    assert me['user_id'] == uid and me['employee_id'] == employee_id
    assert not me['is_super'] and set(me['permissions']) == grants


async def set_approver(s, kinds, reviewer_id):
    rows = (await s.db.execute(select(FlowTemplate.business_type, FlowTemplateVersion).join(
        FlowTemplateVersion, FlowTemplateVersion.id == FlowTemplate.current_version_id,
    ).where(FlowTemplate.business_type.in_(kinds)))).all()
    assert len(rows) == len(kinds)
    for _, version in rows:
        version.definition = {
            'nodes': [{'id': 'review', 'type': 'approval',
                       'approver_rule': {'type': 'specified_user', 'user_ids': [reviewer_id]}},
                      {'id': 'end', 'type': 'end'}],
            'config': {'auto_pass_same_person': False, 'auto_pass_approved': False},
        }
    await s.db.commit()


async def submit(s, kind, changes):
    body = s.body(kind)
    body['title'] = 'PAY-03 同期合成申请'
    body['detail'].update(changes)
    result = good(await s.client.post('/api/v1/my/requests', json=body), 201)
    assert result['status'] == 'pending'
    return result['instance_id']


async def approve(s, ids, reviewer_id):
    for iid in ids.values():
        node = await s.db.scalar(select(FlowNodeInstance).where(
            FlowNodeInstance.instance_id == iid, FlowNodeInstance.status == 'pending',
        ))
        assert node is not None and node.assignee_id == reviewer_id
        result = good(await s.client.post(f'/api/v1/my/todo/{node.id}/act', json={'action': 'approve'}))
        assert result['status'] == 'approved'
        log = await s.db.scalar(select(FlowActionLog).where(
            FlowActionLog.instance_id == iid, FlowActionLog.action == 'approve',
        ))
        assert log.actor_id == reviewer_id


async def enable_sources(s, outing, trip, overtime):
    # 按实际保存的规则版本取值，包括数据库规范化后的倍率与时间。
    for row in (overtime, outing, trip):
        await s.db.refresh(row)
    await day_plan(s, s.eid, 'makeup', MAKEUP_DAY, MAKEUP_DAY)
    actual_ot = good(await s.client.post('/api/v1/attendance/rule-versions', json={
        'source_id': overtime.id, 'expected_digest': digest(snapshot(overtime)),
        'effective_from': str(MAKEUP_DAY), 'effective_to': str(MAKEUP_DAY),
    }), 201)
    good(await overtime_action(s, actual_ot, 'enabled'))

    rules = {}
    for scene, row in (('outing', outing), ('business_trip', trip)):
        rule = good(await s.client.post('/api/v1/attendance/public-outing-rule-versions', json={
            'source_id': row.id, 'expected_digest': public_digest(public_snapshot(row)),
            'employee_ids': [s.eid], 'effective_from': str(PUBLIC_DAY), 'effective_to': str(PUBLIC_DAY),
        }), 201)
        day, event_id = await day_plan(s, s.eid, scene, PUBLIC_DAY, PUBLIC_DAY)
        rules[scene] = {'rule_id': rule['id'], 'expected_rule_digest': rule['digest'],
                        'day_id': day['id'], 'expected_day_digest': day['digest'], 'event_id': event_id}
    public_root = '/api/v1/attendance/public-attendance'
    plan = good(await s.client.post(public_root, json={
        'name': '同期外出与出差合并计算', 'replaces_id': None,
        'outing': rules['outing'], 'trip': rules['business_trip'],
        'employee_ids': [s.eid], 'start_date': str(PUBLIC_DAY), 'end_date': str(PUBLIC_DAY),
    }), 201)
    await activate(s, public_root, plan)

    body = deepcopy(s.full_save)
    body['policy'].update(punch_exempt=False, leave_type_keys=['personal'])
    exempt = good(await s.client.post('/api/v1/attendance/exempt-review-versions', json=body), 201)
    await enabled(s, name='仅豁免事假扣减', rule_version_id=exempt['id'],
                  expected_rule_digest=exempt['digest'], end_date=str(PUBLIC_DAY))


async def day_row(s, employee_id, day):
    return await s.db.scalar(select(DailyAttendance).where(
        DailyAttendance.employee_id == employee_id, DailyAttendance.work_date == day,
    ).execution_options(populate_existing=True))


async def stable_daily(s, employee_id, day):
    row = await day_row(s, employee_id, day)
    return deepcopy({'raw': source_state(row), 'closing': row.closing_result, 'proof': row.closing_basis})


async def calculate(s, employee_ids, dates):
    return good(await s.client.post('/api/v1/attendance/calculate', json={
        **dates, 'employee_ids': employee_ids, 'use_schedule': True,
    }))


async def historical_payroll(s, ids):
    return (await s.db.execute(select(PayrollDetail.__table__).where(
        PayrollDetail.id.in_(ids),
    ).order_by(PayrollDetail.id))).all()


def assert_pay(view):
    assert view['period'] == PERIOD
    assert D(view['gross_pay']) == EXPECTED_GROSS
    assert D(view['tax']) == 0 and D(view['final_net_pay']) == EXPECTED_GROSS
    items = {row['code']: D(row['amount']) for row in view['items']}
    assert {key: items[key] for key in ('BASE', 'PAY03_OT', 'LEAVE_CHECK')} == {
        'BASE': D(5850), 'PAY03_OT': D(60), 'LEAVE_CHECK': D(0),
    }
    proof = view['attendance_explanation']
    assert proof['processing_kind'] == 'closing'
    assert (proof['actual_minutes'], proof['absent_minutes']) == (585, 375)
    assert (proof['public_minutes'], proof['exempt_leave_minutes'], proof['deducted_leave_minutes']) == (45, 60, 0)
    assert D(proof['absence_payroll_effect']) == 3750


@pytest.mark.asyncio
async def test_same_employee_period_approvals_to_locked_pay_and_own_payslip(wage):
    s = wage
    own_id, other_id, reviewer_employee_id = s.eid, s.people[1].id, s.people[2].id
    employee = await actor(s, '-pay03-employee', own_id, {'portal:access'}, {}, 'self')
    outsider = await actor(s, '-pay03-other', other_id, {'portal:access'}, {}, 'company')
    reviewer = await actor(s, '-pay03-reviewer', reviewer_employee_id, {'portal:access'},
                           {code: {'approval': 'visible'} for code in APPROVAL_CODES}, 'company')
    manager = await actor(s, '-pay03-manager', None, MANAGER_GRANTS,
                          {'payroll:view_amount': {'payroll': 'visible'}}, 'company')
    await set_approver(s, {'leave', 'outing', 'business_trip', 'makeup', 'overtime'}, reviewer[1])
    old_ids = [row.id for row in s.details]
    old_wages = await historical_payroll(s, old_ids)

    # 月报核对当月所有有排班的员工。对照员工也安排完整的工作班和休息班。
    shifts = (await s.db.execute(select(ShiftSchedule.work_date, ShiftSchedule.shift_id).where(
        ShiftSchedule.employee_id == own_id, ShiftSchedule.work_date.between(date(2026, 11, 1), date(2026, 11, 30)),
    ))).all()
    assert len(shifts) == 30
    s.db.add_all([ShiftSchedule(employee_id=other_id, work_date=day, shift_id=shift_id)
                  for day, shift_id in shifts])
    # 2 日只有下班卡，保留独立的公出及豁免贡献；3 日只由正式补卡流程生成两侧卡。
    s.db.add(PunchRecord(employee_id=own_id, work_date=PUBLIC_DAY, punch_type='punch_out', punch_minute=1080,
                          source_system='csv', external_id=s.prefix + '-pay03-out', content_hash='a' * 64))
    s.db.add(MakeupRule(name=s.prefix + '-PAY03', scope_type='employee', scope_values=f'[{own_id}]',
                        allow_both_punches=True, deadline_mode='natural_days', defer_days_limit=0))
    outing = await s.db.get(OutingRule, s.preview_body['source_id'])
    outing.punch_required = outing.count_rest_days = False
    outing.min_minutes = 30
    trip = OutingRule(name=s.prefix + '-PAY03-trip', kind='trip', scope_type='employee', scope_values=f'[{own_id}]',
                     status='active', punch_required=False, count_rest_days=False, min_minutes=30, step_minutes=30, max_minutes=60)
    fields = overtime_values(scope_values=f'[{own_id}]', judge_mode='approval_only', need_approval=True)
    overtime = OvertimeRule(code=s.prefix + '-pay03', name='按已批准申请计时',
                            **{key: value for key, value in fields.items() if key not in ('ratio', 'compensatory_ratio', 'min_apply_hours')},
                            ratio=D('1.5'), compensatory_ratio=D(1), min_apply_hours=D(0))
    base = await s.db.scalar(select(SalaryItem).where(SalaryItem.scheme_id == s.scheme.id, SalaryItem.code == 'BASE'))
    # 合成金额公式让每项可独立复算，不使用正式工资规则。
    base.formula = 'actual_minutes * 10'
    s.db.add_all([trip, overtime, SalaryItem(scheme_id=s.scheme.id, code='PAY03_OT', name='核对加班分钟',
                    formula='workday_ot_minutes', item_type='income', calc_order=3)])
    await s.db.commit()

    app.dependency_overrides.pop(get_current_principal)
    await sign_in(s, manager)
    await enable_sources(s, outing, trip, overtime)
    await sign_in(s, employee)
    requests = {
        'outing': await submit(s, 'outing', {'date': str(PUBLIC_DAY), 'start_time': '09:00', 'end_time': '10:00'}),
        'business_trip': await submit(s, 'business_trip', {'start_date': str(PUBLIC_DAY), 'end_date': str(PUBLIC_DAY),
                                                          'start_time': '09:15', 'end_time': '10:45'}),
        'leave': await submit(s, 'leave', {'start_date': str(PUBLIC_DAY), 'end_date': str(PUBLIC_DAY),
                                           'start_time': '09:30', 'end_time': '10:30', 'days': '.125'}),
        'makeup': await submit(s, 'makeup', {'work_date': str(MAKEUP_DAY), 'date': str(MAKEUP_DAY), 'time': '09:00',
                                             'out_date': str(MAKEUP_DAY), 'out_time': '18:00'}),
        'overtime': await submit(s, 'overtime', {'ot_date': str(MAKEUP_DAY), 'start_time': '18:00',
                                                 'end_time': '19:00', 'hours': '1'}),
    }
    assert len(set(requests.values())) == 5
    await sign_in(s, reviewer)
    await approve(s, requests, reviewer[1])
    for iid in requests.values():
        instance = await s.db.get(FlowInstance, iid)
        assert instance.status == 'approved' and instance.form_snapshot['applicant_employee_id'] == own_id
    for kind in ('outing', 'business_trip'):
        assert await s.db.get(PublicOutingApprovalEffect, requests[kind]) is not None
    leave_effect = await s.db.get(ApprovalBusinessEffect, requests['leave'])
    approved_leave = await s.db.get(LeaveRecord, leave_effect.leave_record_id)
    assert (approved_leave.employee_id, approved_leave.leave_type, approved_leave.leave_days) == (own_id, 'personal', D('.125'))
    assert await s.db.get(OvertimeApprovalEffect, requests['overtime']) is not None
    makeup = await s.db.get(FlowInstance, requests['makeup'])
    cards = (await s.db.scalars(select(PunchRecord).where(
        PunchRecord.employee_id == own_id, PunchRecord.work_date == MAKEUP_DAY, PunchRecord.source_system == SOURCE,
    ))).all()
    assert {row.id for row in cards} == set(makeup.form_snapshot['_makeup_result'].values())
    assert {(row.punch_type, row.punch_minute) for row in cards} == {('punch_in', 540), ('punch_out', 1080)}
    approved_business = await unchanged_business(s)

    await sign_in(s, manager)
    await calculate(s, [own_id, other_id], MONTH)
    public_day, makeup_day = await day_row(s, own_id, PUBLIC_DAY), await day_row(s, own_id, MAKEUP_DAY)
    coverage = public_day.public_basis['day']['coverage']
    assert {source['kind']: source['instance_id'] for source in public_day.public_basis['day']['public_sources']} == {
        kind: requests[kind] for kind in ('outing', 'business_trip')
    }
    assert (coverage['outing_trip_overlap_minutes'], coverage['public_minutes'], coverage['exempt_leave_minutes']) == (15, 45, 60)
    assert public_day.public_result['actual_minutes'] == 105 and public_day.public_result['unproved_minutes'] == 375
    assert makeup_day.actual_minutes == 480 and not makeup_day.is_missing_punch and makeup_day.workday_ot_minutes == 60
    assert [source['instance_id'] for source in makeup_day.overtime_basis['source_records']] == [requests['overtime']]
    good(await s.client.post('/api/v1/attendance/monthly-report/generate', params={'period': PERIOD}))

    payload = {**MONTH, 'employee_ids': [own_id]}
    closing = good(await s.client.post(LOCKS + '/preview', json=payload))
    assert closing['complete'], closing['first_issue']
    assert closing['employee_ids'] == [own_id] and closing['total_projected_absent_minutes'] == 375
    raw_day = await stable_daily(s, own_id, PUBLIC_DAY)
    receipt = good(await s.client.post(LOCKS, json={**payload, 'name': 'PAY-03 按人锁定',
                       'reason': '仅核定该员工本工资期', 'preview_token': closing['preview_token']}), 201)
    assert receipt['employee_ids'] == [own_id] and receipt['closing_confirmed']
    frozen = await stable_daily(s, own_id, PUBLIC_DAY)
    assert frozen['raw'] == raw_day['raw'] and frozen['closing']['absent_minutes'] == 375
    assert (await day_row(s, other_id, PUBLIC_DAY)).closing_result is None
    recalculated = await calculate(s, [own_id, other_id], {'start_date': str(PUBLIC_DAY), 'end_date': str(PUBLIC_DAY)})
    assert recalculated['computed_days'] == 1
    assert [entry['employee_id'] for entry in recalculated['skipped_locked_employees']] == [own_id]
    assert await stable_daily(s, own_id, PUBLIC_DAY) == frozen

    report = good(await s.client.get('/api/v1/attendance/monthly-report', params={'period': PERIOD}))
    [row] = [entry for entry in report['items'] if entry['employee_id'] == own_id]
    result = row['attendance_result']
    assert row['uses_daily_closing'] and not row['needs_refresh']
    assert (result['actual_minutes'], result['confirmed_absent_minutes'], result['workday_ot_minutes']) == (585, 375, 60)
    calculated = good(await s.wcalc())
    task_id = calculated['task_id']
    pay = await detail(s, task_id)
    pay_id = pay.id
    assert (pay.employee_id, pay.period, pay.status) == (own_id, PERIOD, 'draft')
    assert_pay(good(await s.client.get(f'{PAYROLL}/details/{pay_id}')))
    good(await s.client.post(f'{PAYROLL}/tasks/{task_id}/lock', json={}))
    locked = good(await s.client.get(f'{PAYROLL}/details/{pay_id}'))
    assert locked['status'] == 'locked'
    assert_pay(locked)
    issued = good(await s.client.post(f'{PAYROLL}/details/{pay_id}/payslip', json={}), 201)
    assert issued['detail_id'] == pay_id and not issued['already_issued']
    repeated = good(await s.client.post(f'{PAYROLL}/details/{pay_id}/payslip', json={}), 201)
    assert repeated['already_issued'] and repeated['payslip_id'] == issued['payslip_id']

    await sign_in(s, employee)
    attendance = good(await s.client.get('/api/v1/my/attendance/summary', params={'period': PERIOD}))
    days = {day['work_date']: day for day in attendance['days']}
    first = days[str(PUBLIC_DAY)]['attendance_result']
    second = days[str(MAKEUP_DAY)]
    assert (first['actual_minutes'], first['absent_minutes'], first['pending_makeup_minutes']) == (105, 375, 0)
    assert second['attendance_result']['actual_minutes'] == 480 and second['ot_minutes'] == 60
    own = good(await s.client.get(f'{PAYS}/{pay_id}'))
    assert own['payslip_id'] == issued['payslip_id'] and not own['acknowledged']
    assert_pay(own)
    good(await s.client.post(f'{PAYS}/{pay_id}/acknowledge', json={}))
    await sign_in(s, outsider)
    assert (await s.client.get(f'{PAYS}/{pay_id}')).status_code == 404
    await sign_in(s, employee)
    [item] = [entry for entry in good(await s.client.get(PAYS)) if entry['period'] == PERIOD]
    assert item['detail_id'] == pay_id and item['acknowledged'] and D(item['final_net_pay']) == EXPECTED_GROSS
    assert_pay(good(await s.client.get(f'{PAYS}/{pay_id}')))
    assert await historical_payroll(s, old_ids) == old_wages
    assert await unchanged_business(s) == approved_business
