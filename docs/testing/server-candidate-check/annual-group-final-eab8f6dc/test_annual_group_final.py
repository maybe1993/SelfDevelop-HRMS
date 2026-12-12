"""用正式接口串接两位上传人确认、年度试算、锁定与独立回读。仅在服务器隔离库。"""
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.core.session import invalidate_sessions_for_users
from app.models.annual_opening_review import AnnualOpeningReview
from app.models.annual_payment import AnnualPaymentPlan, AnnualPayrollRecord
from app.models.legacy_payroll import (
    LegacyPayrollEmployee, LegacyPayrollEmployeeVersion, LegacyPayrollWage, LegacyPayrollWageVersion,
)
from app.models.system import Employee, Role, RolePermission, User, UserRole
from tests.test_annual_payroll_api import annual_api, december, get_detail, plan, trial  # noqa: F401
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_legacy_payroll_sources import mapping, source_rows
from tests.test_opening_multiple_uploaders import send_confirmation
from tests.test_opening_payroll_adoption import (
    adopt_form, adoption_api, assert_original, external_wage, link_original, login_peer_specialist,
    read_review, saved_rows, upload_original,
)
from tests.test_payroll_attendance_period_flow import amounts
from tests.test_payroll_transactions import payroll_transactions, read_state  # noqa: F401

PAYROLL = '/api/v1/payroll'
SEPTEMBER, OCTOBER, NOVEMBER, DECEMBER = ('2026-09', '2026-10', '2026-11', '2026-12')
TOTAL = '200.00'
GROSS = Decimal('39800.00')
PAYROLL_GRANTS = ['payroll:read', 'payroll:calculate', 'payroll:lock']
AMOUNTS_VISIBLE = {'payroll:view_amount': {'payroll': 'visible'}}


def response_value(response, expected=200):
    assert response.status_code == expected, response.text
    return response.json()


@pytest_asyncio.fixture
async def group_calculator(payroll_transactions):
    s = payroll_transactions
    username = 'group_calc_' + uuid4().hex[:12]
    created = await s.a.post('/api/v1/rbac/roles', json=dict(code=username, name='年度款合成试算专员',
        data_scope_type='company', permission_codes=PAYROLL_GRANTS, field_visibility=AMOUNTS_VISIBLE))
    role_id = response_value(created, 201)['id']
    user_ids = []
    try:
        async with s.factory.begin() as db:
            password_hash = (await db.get(User, s.uid)).password_hash
            user = User(username=username, password_hash=password_hash, status='active', must_change_password=False)
            db.add(user)
            await db.flush()
            user_ids.append(user.id)
            db.add(UserRole(user_id=user.id, role_id=role_id))
        worker = s.client()
        response_value(await worker.post('/api/v1/auth/login', json={'username': username, 'password': s.password}))
        worker.headers['X-CSRF-Token'] = worker.cookies['csrf_token']
        who = response_value(await worker.get('/api/v1/auth/me'))
        assert who['user_id'] == user.id and not who['is_super']
        assert set(who['permissions']) == set(PAYROLL_GRANTS) and who['field_visibility'] == AMOUNTS_VISIBLE
        assert worker.cookies['session_id'] != s.b.cookies['session_id']
        yield worker, user.id
    finally:
        await invalidate_sessions_for_users(s.redis, user_ids)
        async with s.factory.begin() as db:
            await db.execute(delete(UserRole).where(UserRole.user_id.in_(user_ids)))
            await db.execute(delete(User).where(User.id.in_(user_ids)))
            await db.execute(delete(RolePermission).where(RolePermission.role_id == role_id))
            await db.execute(delete(Role).where(Role.id == role_id))


@pytest_asyncio.fixture
async def review_api(group_calculator, annual_api):
    """复用 adoption_api 的真实上传人及清理，11 月保留待试算的年度工资。"""
    # 先建立试算账号，annual_api 才能在账号删除前清理有经办人外键的年度记录。
    s = annual_api
    s.group_calculator, s.group_calculator_id = group_calculator
    s.review_path = f'/api/v1/hr/employees/{s.eid}/annual-opening-sources/reviews'
    s.native_api_path = s.review_path.removesuffix('reviews') + 'native'
    s.native_api_other = s.eid  # 沿用 adoption_api 绑定真实专员的入口，只使用夹具自己的员工。
    s.lp_prefix = 'AnnualGroup-' + uuid4().hex[:12]
    try:
        async with s.factory.begin() as db:
            employee = await db.get(Employee, s.eid)
            employee.hire_date = datetime(2026, 9, 1, tzinfo=timezone.utc)
        await plan(s, opening=dict(through_period=OCTOBER, paid_annual=TOTAL, pending_deductions=[]))
        yield s
    finally:
        # adoption_api 已删除本用例上传的原件、关联及另一上传人的回执，余下记录仅按本员工或前缀清理。
        async with s.factory.begin() as db:
            review_ids = await db.scalars(select(AnnualOpeningReview.id).where(
                AnnualOpeningReview.employee_id == s.eid).order_by(AnnualOpeningReview.id.desc()))
            for review_id in review_ids.all():
                await db.execute(delete(AnnualOpeningReview).where(AnnualOpeningReview.id == review_id))
            maps = select(LegacyPayrollEmployee.id).where(LegacyPayrollEmployee.source_system.startswith(s.lp_prefix))
            wages = select(LegacyPayrollWage.id).where(LegacyPayrollWage.mapping_id.in_(maps))
            await db.execute(delete(LegacyPayrollWageVersion).where(LegacyPayrollWageVersion.wage_id.in_(wages)))
            await db.execute(delete(LegacyPayrollWage).where(LegacyPayrollWage.mapping_id.in_(maps)))
            await db.execute(delete(LegacyPayrollEmployeeVersion).where(LegacyPayrollEmployeeVersion.mapping_id.in_(maps)))
            await db.execute(delete(LegacyPayrollEmployee).where(LegacyPayrollEmployee.id.in_(maps)))


async def register_wage(s, employee_mapping, *, period, amount, kind, worker, user_id):
    original = await external_wage(s, employee_mapping, s.eid, period=period, amount=amount, kind=kind)
    document_id = await upload_original(s, original, kind, client=worker, uploader_id=user_id)
    await link_original(s, s.eid, original, document_id, client=worker, linker_id=user_id)
    return original, document_id, user_id


async def annual_records(s):
    async with s.factory() as db:
        rows = (await db.execute(select(AnnualPayrollRecord.__table__).where(
            AnnualPayrollRecord.employee_id == s.eid).order_by(AnnualPayrollRecord.period))).mappings().all()
        return [dict(row) for row in rows]


async def lock_and_check_replay(s, task_id):
    path = f'{PAYROLL}/tasks/{task_id}/lock'
    first = response_value(await s.group_calculator.post(path, json={}))
    assert first['status'] == 'locked' and first['idempotent'] is False
    after = await read_state(s)
    annual = await annual_records(s)
    repeated = response_value(await s.group_calculator.post(path, json={}))
    assert repeated['status'] == 'locked' and repeated['idempotent'] is True
    assert await read_state(s) == after and await annual_records(s) == annual
    return annual, after['ledger']


@pytest.mark.asyncio
@pytest.mark.parametrize('two_september_sources', [False, True], ids=['two-months', 'sept-two-distinct-sources'])
async def test_uploaders_enable_actual_annual_trial_and_lock_after_both_confirm(adoption_api, two_september_sources):
    s = adoption_api
    peer, peer_id = await login_peer_specialist(s)
    september_map, _ = await mapping(s)
    peer_map, _ = await mapping(s, suffix='-second-source')
    first = await register_wage(s, september_map, period=SEPTEMBER,
        amount='100.00' if two_september_sources else '150.00', kind='csv', worker=s.specialist, user_id=s.uid)
    october = await register_wage(s, peer_map, period=OCTOBER, amount='50.00', kind='xlsx', worker=peer, user_id=peer_id)
    originals = [first, october]
    if two_september_sources:
        other = await register_wage(s, peer_map, period=SEPTEMBER, amount='50.00', kind='xlsx', worker=peer, user_id=peer_id)
        assert september_map.mapping_id != peer_map.mapping_id and first[1] != other[1]
        assert first[0][0].mapping_version_id == september_map.id
        assert other[0][0].mapping_version_id == peer_map.id
        originals.append(other)
    expected_months = [dict(period=SEPTEMBER, amount='150.00', wage_count=2 if two_september_sources else 1),
        dict(period=OCTOBER, amount='50.00', wage_count=1)]
    for worker, periods in ((s.specialist, [SEPTEMBER]), (peer, [SEPTEMBER, OCTOBER] if two_september_sources else [OCTOBER])):
        view = await read_review(worker, s.review_path)
        assert view['my_periods'] == periods and view['pending_uploaders'] == 2
        assert view['external_months'] == [dict(row, source='external') for row in expected_months]

    old_draft = await amounts(s, s.tids[0])
    old_payroll = await read_state(s)
    external = await source_rows(s)
    response_value(await trial(s, client=s.group_calculator), 409)
    assert await amounts(s, s.tids[0]) == old_draft and await read_state(s) == old_payroll
    assert await annual_records(s) == []

    body = await adopt_form(s, s.specialist)
    assert body['confirmations'] == []
    partial = await send_confirmation(s, s.specialist, body)
    assert partial['review']['created_by'] == s.uid and partial['review']['status'] == 'AWAITING_UPLOADERS'
    assert partial['payroll_integration'] is False
    partial_rows = await saved_rows(s, s.eid)
    blocked = response_value(await trial(s, client=s.group_calculator), 409)
    assert '上传人确认' in blocked['message']
    assert await amounts(s, s.tids[0]) == old_draft and await read_state(s) == old_payroll
    assert await annual_records(s) == [] and await source_rows(s) == external
    repeated = await send_confirmation(s, s.specialist, body)
    assert repeated['idempotent'] is True and repeated['id'] == partial['id']
    assert await saved_rows(s, s.eid) == partial_rows

    completed = await send_confirmation(s, peer, await adopt_form(s, peer))
    adopted = completed['review']
    assert completed['payroll_integration'] is True and adopted['created_by'] == peer_id
    assert adopted['opening']['paid_annual'] == TOTAL and adopted['months'] == expected_months
    assert (await read_review(s.b, s.review_path))['payroll_integration'] is True
    expected_review = dict(review_id=adopted['id'], digest=adopted['digest'], paid_annual=TOTAL,
        months=[dict(period=row['period'], amount=row['amount']) for row in expected_months])
    async with s.factory() as db:
        stored_plan = await db.get(AnnualPaymentPlan, adopted['plan_id'])
        opening_before = stored_plan.opening_balance
        assert opening_before == dict(through_period=OCTOBER, paid_annual=TOTAL, pending_deductions=[])

    november = response_value(await trial(s, client=s.group_calculator))['task_id']
    assert november == s.tids[0]
    original_november = await get_detail(s, november)
    assert original_november.gross_pay == 0
    assert original_november.annual_payroll_basis['sources']['context']['opening_review'] == expected_review
    november_records, _ = await lock_and_check_replay(s, november)
    assert len(november_records) == 1 and november_records[0]['period'] == NOVEMBER
    assert november_records[0]['concentrated_amount'] == 0
    november_locked = await amounts(s, november)

    await december(s)
    december_task = response_value(await trial(s, period=DECEMBER, client=s.group_calculator))['task_id']
    assert december_task != november and december_task not in s.tids
    s.tids.append(december_task)
    december_detail = await get_detail(s, december_task)
    # 9 月起薪，每月 10000；12 月应发四个月 40000 减去历史已发 200。
    assert december_detail.gross_pay == GROSS and december_detail.net_pay == GROSS - december_detail.tax - 1200
    assert december_detail.annual_payroll_basis['sources']['context']['opening_review'] == expected_review
    records, tax = await lock_and_check_replay(s, december_task)
    assert records[0] == november_records[0]
    assert [(row['period'], row['concentrated_amount'], row['created_by']) for row in records] == [
        (NOVEMBER, Decimal(0), s.group_calculator_id), (DECEMBER, GROSS, s.group_calculator_id)]
    assert Decimal(tax['income']) == GROSS and Decimal(tax['tax']) == december_detail.tax
    assert Decimal(tax['deduction']) == 1200 and tax['version'] == 2
    assert await amounts(s, november) == november_locked
    after = response_value(await s.b.get(f'{PAYROLL}/details/{december_detail.id}'))
    assert after['status'] == 'locked' and Decimal(after['gross_pay']) == GROSS
    assert Decimal(after['annual_explanation']['concentrated_amount']) == GROSS
    assert await source_rows(s) == external
    for original, document_id, user_id in originals:
        await assert_original(s, s.eid, document_id, original, uploader_id=user_id, linker_id=user_id)
    async with s.factory() as db:
        assert (await db.get(AnnualPaymentPlan, adopted['plan_id'])).opening_balance == opening_before
