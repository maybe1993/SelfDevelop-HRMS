"""AC-04 PAY-G09，审核计件与计时工资合计后只扣一次已核定旷工。"""

from decimal import Decimal

import pytest
from sqlalchemy import delete, select

from app.models.attendance import DailyAttendance, PunchRecord
from app.models.attendance_lock import AttendanceLock, AttendanceLockEvent
from app.models.payroll import PayslipIssue, SalaryItem
from tests.test_demo_payroll_reconciliation import demo_month  # noqa: F401
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_insurance_piecework_visibility import role_login
from tests.test_monthly_salary_rate_segments_flow import day, recalculate_attendance, statement
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401
from tests.test_piecework import approve, line, payload, piecework_state, set_piecework_price, submit  # noqa: F401


ROOT = '/api/v1/payroll'
PERIOD_LOCKS = '/api/v1/attendance/settings/period-locks'
ABSENT_DAY = day(27)


def reply(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


@pytest.mark.asyncio
async def test_mixed_hourly_piecework_deducts_confirmed_absence_once_and_explains_locked_payslip(demo_month):
    sample = demo_month
    attendance_lock = payslip_id = None
    try:
        async with sample.factory.begin() as db:
            # 演示月原有一次四小时早退。本例恢复该日完整打卡，只留一天待核实缺卡。
            end_card = (await db.execute(select(PunchRecord).where(
                PunchRecord.employee_id == sample.eid, PunchRecord.work_date == day(30),
                PunchRecord.punch_type == 'punch_out',
            ))).scalar_one()
            end_card.punch_minute = 1080
            await db.execute(delete(PunchRecord).where(
                PunchRecord.employee_id == sample.eid, PunchRecord.work_date == ABSENT_DAY,
            ))
            hourly = (await db.execute(select(SalaryItem).where(
                SalaryItem.scheme_id == sample.schemes[0], SalaryItem.code == 'BASE',
            ))).scalar_one()
            hourly.name, hourly.formula = '班表计时收入', 'actual_minutes / 60 * 35'
            hourly_id = hourly.id
            db.add(SalaryItem(scheme_id=sample.schemes[0], code='ABS', name='已核定旷工扣款',
                              formula='absent_minutes / 60 * 35', item_type='deduction',
                              taxable=True, calc_order=10))
        await recalculate_attendance(sample)

        date_range = dict(employee_ids=[sample.eid], start_date=str(ABSENT_DAY), end_date=str(ABSENT_DAY))
        review = reply(await sample.a.post(PERIOD_LOCKS + '/preview', json=date_range))
        [candidate] = review['rows']
        assert review['complete'] and candidate['projected_absent_minutes'] == 480
        attendance_lock = reply(await sample.a.post(PERIOD_LOCKS, json={
            **date_range, 'name': '合成混合工资缺勤核定', 'reason': '核对该日无打卡和出勤后确认',
            'preview_token': review['preview_token'],
        }), 201)
        assert attendance_lock['closing_confirmed']
        async with sample.factory() as db:
            rows = (await db.scalars(select(DailyAttendance).where(DailyAttendance.employee_id == sample.eid))).all()
            [absence] = [row for row in rows if row.work_date == ABSENT_DAY]
            assert sum(row.standard_minutes for row in rows) == 10080  # 21 个八小时班。
            assert sum(row.actual_minutes for row in rows) == 9600    # 正常出勤 20 班。
            assert absence.closing_result['absent_minutes'] == 480 and absence.closing_result['actual_minutes'] == 0
            assert absence.closing_basis['event_id'] == attendance_lock['event_id']
            daily_id = absence.id

        await set_piecework_price(sample, '3.50', employee_id=sample.eid)
        await set_piecework_price(sample, '4', project='第二种工序', employee_id=sample.eid)
        version = await submit(sample, payload(sample, rows=[
            line('1200', '3.50'), line('50', '4', '第二种工序'),
        ]))
        reply(await approve(sample, version))

        worker_perms = ['payroll:read', 'payroll:calculate', 'payroll:lock', 'payroll:issue_payslip']
        specialist = await role_login(sample, worker_perms, {'payroll:view_amount': {'payroll': 'visible'}})
        identity = reply(await specialist.get('/api/v1/auth/me'))
        assert not identity['is_super'] and identity['user_id'] == sample.uid
        request = dict(period='2026-11', scheme_id=sample.schemes[0], employee_ids=[sample.eid])
        before = await statement(sample)
        # 计时已按实到分钟少算一班，额外再扣一次的配置应被拒绝。
        duplicate = await specialist.post(ROOT + '/calculate', json=request)
        assert duplicate.status_code == 404 and '重复扣款' in duplicate.json()['message']
        reader, login = await sample.login(is_admin=True)
        assert login.status_code == 200 and reader.cookies['session_id'] != specialist.cookies['session_id']
        preserved = reply(await reader.get(f"{ROOT}/details/{before['detail']['id']}"))
        assert preserved['status'] == before['detail']['status'] == 'draft'
        assert Decimal(preserved['gross_pay']) == before['detail']['gross_pay']
        assert await statement(sample) == before

        async with sample.factory.begin() as db:
            fixed = await db.get(SalaryItem, hourly_id)
            fixed.formula = 'standard_minutes / 60 * 35'
        trial = reply(await specialist.post(ROOT + '/calculate', json=request))
        draft = await statement(sample)
        task_id, detail_id = draft['task']['id'], draft['detail']['id']
        assert trial['task_id'] == task_id and draft['detail']['status'] == 'draft'
        assert not draft['tax']
        wage_fields = ('gross_pay', 'taxable_income', 'si_employee', 'hf_employee', 'tax', 'net_pay')
        wanted = (10280, 10000, 500, 100, 132, 9268)
        assert tuple(draft['detail'][key] for key in wage_fields) == wanted
        expected_lines = {'BASE': Decimal(5880), 'PIECE': Decimal(4400), 'ABS': Decimal(280), 'SIHF': Decimal(600)}
        assert {code: row['amount'] for code, row in draft['lines'].items()} == expected_lines
        piece = draft['detail']['piecework_payroll_basis']
        assert piece['version_id'] == version and Decimal(piece['amount']) == expected_lines['PIECE']
        basis = draft['detail']['absence_payroll_basis']
        assert basis['absent_minutes'] == draft['detail']['attendance_snapshot']['closing_attendance']['absent_minutes'] == 480
        assert Decimal(basis['fields']['standard_minutes']) == 10080
        assert Decimal(basis['fields']['actual_minutes']) == 9600
        assert tuple(Decimal(basis['result'][field]) for field in (
            'pre_tax_effect', 'ratio_effect', 'explicit_effect', 'tax_income_reduction', 'pre_tax_pay',
        )) == (280, 0, 280, 280, 9400)

        lock_url = f'{ROOT}/tasks/{task_id}/lock'
        reply(await specialist.post(lock_url, json={}))
        locked = await statement(sample)
        assert locked['detail']['id'] == detail_id and locked['detail']['status'] == 'locked'
        assert tuple(locked['detail'][key] for key in wage_fields) == wanted and locked['lines'] == draft['lines']
        for field in ('absence_payroll_basis', 'piecework_payroll_basis', 'tax_snapshot', 'attendance_snapshot'):
            assert locked['detail'][field] == draft['detail'][field]
        [ledger] = locked['tax']
        assert (ledger['cumulative_income'], ledger['cumulative_special_deduction'], ledger['cumulative_tax_free'],
                ledger['cumulative_tax_paid'], ledger['version']) == (10000, 600, 0, 132, 1)
        assert reply(await specialist.post(lock_url, json={}))['idempotent'] is True
        assert await statement(sample) == locked

        management_url = f'{ROOT}/details/{detail_id}'
        independent, login = await sample.login()
        assert login.status_code == 200 and independent.cookies['session_id'] != specialist.cookies['session_id']
        manager_view = reply(await independent.get(management_url))
        issued = reply(await specialist.post(management_url + '/payslip'), 201)
        payslip_id = issued['payslip_id']
        assert issued['detail_id'] == detail_id
        employee = await role_login(sample, ['portal:access'], {})
        assert employee.cookies['session_id'] != independent.cookies['session_id']
        assert reply(await employee.get('/api/v1/auth/me'))['employee_id'] == sample.eid
        personal = reply(await employee.get(f'{ROOT}/my/payslips/{detail_id}'))
        assert (personal['payslip_id'], personal['status'], personal['period']) == (payslip_id, 'locked', '2026-11')
        assert (await employee.get(management_url)).status_code == 403

        for view in (manager_view, personal):
            assert {row['code']: Decimal(row['amount']) for row in view['items']} == expected_lines
            assert tuple(Decimal(view[key]) for key in ('gross_pay', 'tax', 'net_pay', 'final_net_pay')) == (
                10280, 132, 9268, 9268,
            )
            tax_view = view['tax_explanation']
            assert tuple(Decimal(tax_view[key]) for key in ('cumulative_taxable', 'tax_rate', 'month_tax')) == (
                4400, Decimal('.03'), 132,
            )
            assert not view['adjustments']
            absence_view = view['attendance_explanation']
            assert absence_view['absent_minutes'] == 480
            assert Decimal(absence_view['absence_payroll_effect']) == Decimal(absence_view['absence_tax_income_reduction']) == 280
            piece_view = view['piecework_explanation']
            assert Decimal(piece_view['amount']) == 4400
            assert [(Decimal(row['quantity']), Decimal(row['unit_price']), Decimal(row['amount']))
                    for row in piece_view['lines']] == [(1200, Decimal('3.50'), 4200), (50, 4, 200)]
        assert await statement(sample) == locked
        async with sample.factory() as db:
            event = await db.get(AttendanceLockEvent, attendance_lock['event_id'])
            assert event.action == 'locked' and event.closing_basis['rows'][0]['daily_id'] == daily_id
    finally:
        async with sample.factory.begin() as db:
            if payslip_id is not None:
                await db.execute(delete(PayslipIssue).where(
                    PayslipIssue.id == payslip_id, PayslipIssue.employee_id == sample.eid,
                ))
            if attendance_lock is not None:
                await db.execute(delete(AttendanceLockEvent).where(AttendanceLockEvent.lock_id == attendance_lock['id']))
                await db.execute(delete(AttendanceLock).where(AttendanceLock.id == attendance_lock['id']))
