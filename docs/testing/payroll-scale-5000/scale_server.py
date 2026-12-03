"""仅在独立空库执行一份月度工资试算，使用真实登录和月度 API。"""
import json
import os
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from time import perf_counter
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, insert, select, text
from sqlalchemy.engine import make_url

from app.core.config import get_settings
from app.core.db import get_sessionmaker
from app.core.security import hash_password
from app.main import app
from app.models.attendance import AttendanceShift, DailyAttendance, PunchRecord, ShiftSchedule
from app.models.hr import SalaryProfile
from app.models.insurance import EmployeeInsurance, SiPolicy, SiPolicyRate
from app.models.payroll import PayrollDetail, PayrollDetailItem, PayrollTask, PayslipIssue, SalaryItem, SalaryScheme, TaxLedger
from app.models.system import Employee, Role, User, UserRole
from tests.payroll_tax_fixtures import seed_tax_configuration


COMPLETE_CALENDAR = os.environ.get('PAYROLL_SCALE_SAMPLE') == 'calendar'
PERIOD = '2026-07' if COMPLETE_CALENDAR else '2026-09'
START = date.fromisoformat(PERIOD + '-01')
END = date.fromisoformat(PERIOD + ('-31' if COMPLETE_CALENDAR else '-30'))
DAYS = [START + timedelta(days=index) for index in range((END - START).days + 1)]
FULL_MONTH_EMPLOYEES = 2
PREP_BATCH = 200
MONEY_FIELDS = ('gross_pay', 'si_employee', 'hf_employee', 'tax', 'net_pay')
FULL_MONTH = tuple(map(Decimal, ('6000', '50', '10', '28.20', '5911.80')))
LAST_DAY = tuple(map(Decimal, ('199.80', '50', '10', '0', '139.80')))
RELATIONS = ('employee', 'shift_schedule', 'punch_record', 'daily_attendance', 'payroll_detail', 'payroll_detail_item')


def progress(stage, **data):
    print('PAYROLL_SCALE ' + json.dumps({'stage': stage, **data}, sort_keys=True), flush=True)


def validated(response, step, expected=200):
    if response.status_code != expected:
        body = response.json()
        # 记录错误种类，原请求及响应内容只保存在服务器的私有作业中。
        progress('http_failure', step=step, status=response.status_code, code=body.get('code'))
        pytest.fail(f'{step}: {response.status_code} {str(body.get("message", ""))[:320]}')
    return response.json()


def works_full_month(index):
    return COMPLETE_CALENDAR or index < FULL_MONTH_EMPLOYEES


async def authenticate(client, username, password):
    validated(await client.post('/api/v1/auth/login', json={'username': username, 'password': password}), 'login')
    client.headers['X-CSRF-Token'] = client.cookies['csrf_token']
    return validated(await client.get('/api/v1/auth/me'), 'auth/me')['user_id']


async def seed(factory, count):
    tokens = [uuid4().hex for _ in range(2)]
    async with factory() as db:
        for model in (Employee, PayrollTask, PayrollDetail, TaxLedger, PayslipIssue):
            assert await db.scalar(select(func.count()).select_from(model)) == 0, model.__name__
        role = Role(code='uat02-scale', name='工资规模隔离账号', is_super=True, status='active')
        users = [User(username=f'uat-scale-{index}', password_hash=hash_password(token), status='active',
                      must_change_password=False) for index, token in enumerate(tokens)]
        work = AttendanceShift(code='uat02-work', name='演示工作班', start_minute=540, end_minute=1080,
                               break_start_minute=720, break_end_minute=780, status='active')
        rest = AttendanceShift(code='uat02-rest', name='演示休息班', shift_kind='rest', start_minute=0,
                               end_minute=0, standard_minutes=0, status='active')
        scheme = SalaryScheme(code='uat02-month-scale', name='演示月薪按出勤折算', status='published', effective_from=START)
        policy = SiPolicy(code='uat02-scale-si', name='演示参保费率', effective_from=START, status='active')
        db.add_all([role, *users, work, rest, scheme, policy])
        await db.flush()
        db.add_all([UserRole(user_id=user.id, role_id=role.id) for user in users])
        db.add_all([
            SalaryItem(scheme_id=scheme.id, code='BASE', name='演示应发工资', formula='base_salary * attendance_factor',
                       item_type='income'),
            SalaryItem(scheme_id=scheme.id, code='SIHF', name='个人社保公积金', formula='si_employee + hf_employee',
                       item_type='deduction', calc_order=1),
        ])
        db.add_all([SiPolicyRate(policy_id=policy.id, kind=kind, employee_rate=Decimal('.01'), employer_rate=Decimal('.01'),
                   base_floor=Decimal('1000'), base_ceiling=Decimal('30000'))
                   for kind in ('pension', 'medical', 'unemployment', 'work_injury', 'maternity', 'housing')])

        by_employee = {}
        for offset in range(0, count, PREP_BATCH):
            rows = []
            for index in range(offset, min(offset + PREP_BATCH, count)):
                hired = START if works_full_month(index) else END
                rows.append(dict(employee_no=f'UAT-SCALE-{index:05d}', name='合成演示员工', status='active',
                                 hire_date=datetime(hired.year, hired.month, hired.day, tzinfo=timezone.utc)))
            inserted = (await db.execute(insert(Employee).returning(Employee.id, Employee.employee_no), rows)).all()
            by_employee.update({employee_id: int(number.rsplit('-', 1)[1]) for employee_id, number in inserted})
            await db.execute(insert(SalaryProfile), [dict(employee_id=employee_id, effective_from=START,
                             monthly_salary=Decimal('6000'), status='active') for employee_id, _ in inserted])
            await db.execute(insert(EmployeeInsurance), [dict(employee_id=employee_id, policy_id=policy.id,
                             effective_from=START, declared_base=Decimal('1000'), base_year=START.year, status='active')
                             for employee_id, _ in inserted])

            schedules, punches = [], []
            for employee_id, number in inserted:
                for day in DAYS if works_full_month(by_employee[employee_id]) else (END,):
                    working = day.weekday() < 5
                    schedules.append(dict(employee_id=employee_id, work_date=day, shift_id=work.id if working else rest.id))
                    if working:
                        for side, minute in [('punch_in', 540), ('punch_out', 1080)]:
                            punches.append(dict(employee_id=employee_id, work_date=day, punch_type=side, punch_minute=minute,
                                           source_system='csv', external_id=f'{number}-{day}-{side}', content_hash='a' * 64))
            await db.execute(insert(ShiftSchedule), schedules)
            await db.execute(insert(PunchRecord), punches)

        await seed_tax_configuration(db, by_employee, periods=(PERIOD,), actor=users[0].id)
        await db.commit()
        return scheme.id, dict(by_employee), [user.username for user in users], tokens


async def prepare_attendance(client, indices):
    full_ids = [employee_id for employee_id, index in indices.items() if works_full_month(index)]
    sparse_ids = [employee_id for employee_id, index in indices.items() if not works_full_month(index)]
    batches = [(group[offset:offset + PREP_BATCH], first) for group, first in [(full_ids, START), (sparse_ids, END)]
               for offset in range(0, len(group), PREP_BATCH)]
    total = 0
    for index, (employee_ids, first) in enumerate(batches, 1):
        response = await client.post('/api/v1/attendance/calculate', json={
            'employee_ids': employee_ids, 'start_date': first.isoformat(), 'end_date': END.isoformat()})
        result = validated(response, 'recalculate_attendance')
        assert result['computed_days'] == len(employee_ids) * ((END - first).days + 1)
        assert result['skipped_locked_employees'] == []
        total += result['computed_days']
        if index == 1 or index % 5 == 0 or index == len(batches):
            progress('attendance_batch', completed=index, batches=len(batches), verified_daily_rows=total)
    return total


def expected_money(index):
    return FULL_MONTH if works_full_month(index) else LAST_DAY


async def read_back(factory, reader, task_id, indices, daily_count):
    count = len(indices)
    page_size = 100
    page_count = (count + page_size - 1) // page_size
    pages = sorted({1, (page_count + 1) // 2, page_count})
    sampled = {}
    tokens = set()
    for page in pages:
        result = validated(await reader.get(f'/api/v1/payroll/tasks/{task_id}/details',
                           params={'page': page, 'page_size': page_size}), 'draft_detail_page')
        assert result['total'] == count and result['task_id'] == task_id
        assert len(result['items']) == min(page_size, count - (page - 1) * page_size)
        tokens.add(result['read_token'])
        for item in result['items']:
            index = indices[item['employee_id']]
            assert not item['insurance_needs_refresh'] and not item['payslip_issued']
            assert item['employee_id'] not in sampled and item['status'] == 'draft'
            assert tuple(Decimal(item[name]) for name in ('gross_pay', 'tax', 'net_pay')) == tuple(
                expected_money(index)[pos] for pos in (0, 3, 4))
            sampled[item['employee_id']] = item['id']
    assert len(tokens) == 1
    picked = [min(sampled, key=indices.get), max(sampled, key=indices.get)]
    for employee_id in picked:
        detail = validated(await reader.get(f'/api/v1/payroll/details/{sampled[employee_id]}'), 'draft_detail')
        assert detail['employee_id'] == employee_id and detail['period'] == PERIOD
        assert not detail['attendance_needs_refresh'] and detail['status'] == 'draft'
        assert tuple(Decimal(detail[key]) for key in MONEY_FIELDS) == expected_money(indices[employee_id])
        assert {row['code'] for row in detail['items']} == {'BASE', 'SIHF'}

    # 新会话只读核对同一任务中全部员工、过程金额、明细行及未动的工资台账。
    async with factory() as db:
        await db.execute(text('SET TRANSACTION READ ONLY'))
        task = await db.get(PayrollTask, task_id)
        assert task.status == 'calculated' and task.period == PERIOD and task.employee_count == count
        assert await db.scalar(select(func.count()).select_from(DailyAttendance)) == daily_count
        assert await db.scalar(select(func.count()).select_from(PayrollTask)) == 1
        assert await db.scalar(select(func.count()).select_from(PayrollDetailItem)) == count * 2
        assert await db.scalar(select(func.count()).select_from(PayslipIssue)) == 0
        assert await db.scalar(select(func.count()).select_from(TaxLedger)) == 0
        rows = (await db.execute(select(PayrollDetail.employee_id, PayrollDetail.period, PayrollDetail.status,
            *(getattr(PayrollDetail, key) for key in MONEY_FIELDS),
            PayrollDetail.attendance_snapshot['days'].as_integer()).where(PayrollDetail.task_id == task_id))).all()
        assert len(rows) == count and {row[0] for row in rows} == set(indices)
        for employee_id, period, status, *values in rows:
            index = indices[employee_id]
            assert period == PERIOD and status == 'draft'
            assert tuple(values[:-1]) == expected_money(index)
            assert values[-1] == (len(DAYS) if works_full_month(index) else 1)
        items = (await db.execute(select(PayrollDetail.employee_id, PayrollDetailItem.item_code, PayrollDetailItem.amount)
            .join(PayrollDetailItem, PayrollDetailItem.detail_id == PayrollDetail.id)
            .where(PayrollDetail.task_id == task_id))).all()
        assert {(employee_id, code) for employee_id, code, _ in items} == {
            (employee_id, code) for employee_id in indices for code in ('BASE', 'SIHF')}
        for employee_id, code, amount in items:
            expected = expected_money(indices[employee_id])
            assert amount == (expected[0] if code == 'BASE' else expected[1] + expected[2])
        expected_tax = sum(expected_money(index)[3] for index in indices.values())
        expected_net = sum(expected_money(index)[4] for index in indices.values())
        assert (task.total_tax, task.total_net) == (expected_tax, expected_net)
        size = await db.scalar(text('SELECT pg_database_size(current_database())'))
        wal_size = await db.scalar(text('SELECT coalesce(sum(size), 0) FROM pg_ls_waldir()'))
        sizes = {table: await db.scalar(text('SELECT pg_total_relation_size(CAST(:name AS regclass))'),
                                      {'name': table}) for table in RELATIONS}
        punches = await db.scalar(select(func.count()).select_from(PunchRecord))
        return dict(rows_checked=count, detail_items=count * 2, daily_attendance_rows=daily_count, punch_rows=punches,
                    api_pages=pages, api_rows_checked=len(sampled), api_detail_rows=len(picked),
                    total_tax=str(expected_tax), total_net=str(expected_net), database_bytes=size,
                    wal_bytes=int(wal_size), relation_bytes=sizes, tax_ledgers=0, issued_payslips=0)


@pytest.mark.asyncio
async def test_one_complete_monthly_payroll_request():
    assert os.environ.get('PAYROLL_SCALE_DISPOSABLE') == '1'
    assert make_url(get_settings().DATABASE_URL).database == 'isolated'
    count = int(os.environ['PAYROLL_SCALE_COUNT'])
    assert count in (10, 5000)
    factory = get_sessionmaker()
    started = perf_counter()
    scheme_id, indices, usernames, tokens = await seed(factory, count)
    assert len(indices) == count
    progress('prepared_sources', staff=count, seconds=round(perf_counter() - started, 3))
    client_options = dict(base_url='https://session.test', headers={'Origin': 'https://session.test'})
    async with AsyncClient(transport=ASGITransport(app=app), **client_options) as writer:
        writer_id = await authenticate(writer, usernames[0], tokens[0])
        attendance_start = perf_counter()
        daily_count = await prepare_attendance(writer, indices)
        progress('prepared_attendance', daily_rows=daily_count, seconds=round(perf_counter() - attendance_start, 3))
        before_calculation = perf_counter()
        progress('payroll_started', period=PERIOD, staff=count)
        response = await writer.post('/api/v1/payroll/calculate', json={'period': PERIOD, 'scheme_id': scheme_id})
        elapsed = perf_counter() - before_calculation
        result = validated(response, 'full_month_calculate')
    assert result['employee_count'] == count and result['status'] == 'calculated' and not result['reused_task']
    assert result['period'] == PERIOD
    progress('payroll_completed', status=200, employee_count=count, seconds=round(elapsed, 3), task_id=result['task_id'])

    read_start = perf_counter()
    async with AsyncClient(transport=ASGITransport(app=app), **client_options) as reader:
        assert await authenticate(reader, usernames[1], tokens[1]) != writer_id
        metrics = await read_back(factory, reader, result['task_id'], indices, daily_count)
    assert Decimal(result['total_tax']) == Decimal(metrics['total_tax'])
    assert Decimal(result['total_net']) == Decimal(metrics['total_net'])
    full_month = sum(works_full_month(index) for index in indices.values())
    progress('verified_payroll', **metrics, employee_count=count, period=PERIOD, payroll_requests=1,
             full_month_employees=full_month, one_day_employees=count - full_month, calendar_days=len(DAYS),
             payroll_under_300_seconds=elapsed < 300,
             payroll_seconds=round(elapsed, 3), readback_seconds=round(perf_counter() - read_start, 3))
