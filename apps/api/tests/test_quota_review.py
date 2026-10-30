"""历史旧账明确确认、并发及范围保护，只在隔离数据库验证。"""
from datetime import date
from decimal import Decimal
import pytest
from sqlalchemy import select, func
from app.models.attendance import LeaveRecord, LeaveQuotaReview
from app.services.permissions import Principal
from app.api.deps import get_current_principal
from app.main import app
from tests.test_leave_usage import quota
from tests.test_approval_completion import completion, act
from tests.test_request_contract import requests_sample, concurrent_requests
from tests.test_hs01_scope import sample
from tests.test_hs02_sessions import accounts


async def old_row(s, start=date(2026, 10, 1), end=date(2026, 10, 1)):
    row = LeaveRecord(employee_id=s.people[0].id, leave_type='personal', start_date=start,
                      end_date=end, start_minute=0, end_minute=1440, leave_days=1, status='approved')
    s.db.add(row)
    await s.db.commit()
    return row


async def preview(s, qid):
    r = await s.client.get(f'/api/v1/attendance/leave-quotas/{qid}/review')
    assert r.status_code == 200, r.text
    return r.json()


async def confirm(s, qid, p, days='1', reason='核对纸质旧账，确认本年度占用'):
    return await s.client.post(f'/api/v1/attendance/leave-quotas/{qid}/review', json={
        'preview_token': p['preview_token'], 'historical_days': days, 'reason': reason})


@pytest.mark.asyncio
async def test_review_preserves_old_record_and_unblocks_new_usage(completion):
    s = completion; q = await quota(s, '5'); qid = q.id
    old = await old_row(s); oldid = old.id
    r, _ = await s.create(); assert r.status_code == 409
    p = await preview(s, qid); assert p['needs_review'] and p['records'][0]['recorded_days'] == '1'
    r = await confirm(s, qid, p); assert r.status_code == 200, r.text
    retry = await confirm(s, qid, p); assert retry.status_code == 200 and retry.json()['idempotent']
    assert (await s.db.execute(select(func.count(LeaveQuotaReview.id)))).scalar_one() == 1
    r, _ = await s.create(); assert r.status_code == 201, r.text
    r = await act(s, r.json()['instance_id']); assert r.status_code == 200, r.text
    await s.db.refresh(q); assert q.used_days == 2 and q.reserved_days == 0
    await s.db.refresh(old); assert old.id == oldid and old.leave_days == 1 and old.status == 'approved'
    p = await preview(s, qid); assert not p['needs_review'] and Decimal(p['managed_used_days']) == 1
    # 重新核对只更改明确确认的历史部分，不能把新凭据已用再扣一次。
    r = await confirm(s, qid, p, '1.5'); assert r.status_code == 200
    await s.db.refresh(q); assert q.used_days == Decimal('2.5')


@pytest.mark.asyncio
async def test_cancelled_history_requires_new_confirmation_without_auto_refund(completion):
    s = completion; q = await quota(s, '5'); qid = q.id; old = await old_row(s); oid = old.id
    p = await preview(s, qid); assert (await confirm(s, qid, p)).status_code == 200
    r = await s.client.patch(f'/api/v1/attendance/leaves/{oid}', json={'status':'cancelled'}); assert r.status_code == 200
    await s.db.refresh(q); assert q.used_days == 1
    p = await preview(s, qid); assert p['needs_review'] and p['records'] == []
    r, _ = await s.create(); assert r.status_code == 409
    p = await preview(s, qid); assert (await confirm(s, qid, p, '0', '旧单已撤销，核实本年历史占用为0')).status_code == 200
    r, _ = await s.create(); assert r.status_code == 201, r.text


@pytest.mark.asyncio
@pytest.mark.parametrize('days,reason', [('NaN','核对'),('Infinity','核对'),('-1','核对'),('0.0000001','核对'),('367','核对'),('3','核对'),('1','   ')])
async def test_invalid_confirmation_does_not_change_ledger(completion, days, reason):
    s = completion; q = await quota(s); qid = q.id; await old_row(s)
    p = await preview(s, qid); r = await confirm(s, qid, p, days, reason); assert r.status_code == 409, r.text
    await s.db.refresh(q); assert q.used_days == 0
    assert (await s.db.execute(select(func.count(LeaveQuotaReview.id)))).scalar_one() == 0


@pytest.mark.asyncio
async def test_stale_preview_and_retry_with_different_amount_are_rejected(completion):
    s = completion; q = await quota(s, '5'); qid = q.id; old = await old_row(s)
    p = await preview(s, qid); old.leave_days = 2; await s.db.commit()
    assert (await confirm(s, qid, p)).status_code == 409
    p = await preview(s, qid); assert (await confirm(s, qid, p, '2')).status_code == 200
    assert (await confirm(s, qid, p, '1')).status_code == 409
    await s.db.refresh(q); assert q.used_days == 2


@pytest.mark.asyncio
async def test_cross_year_never_automatically_splits_old_record(completion):
    s = completion; q = await quota(s, '5'); qid = q.id
    await old_row(s, date(2025, 12, 31), date(2026, 1, 1))
    p = await preview(s, qid); assert p['records'][0]['start_date'] == '2025-12-31' and p['last_confirmed_days'] is None
    assert (await confirm(s, qid, p, '.25', '根据旧排班确认本年度仅0.25天；其他年度另行核对')).status_code == 200
    await s.db.refresh(q); assert q.used_days == Decimal('.25')


@pytest.mark.asyncio
async def test_review_requires_write_permission_and_employee_scope(completion):
    s = completion; q = await quota(s); qid = q.id; await old_row(s)
    uid = s.actor; other = s.people[1].id
    app.dependency_overrides[get_current_principal] = lambda: Principal(uid, 'test', other, frozenset({'leave:read'}), scopes=(('self',frozenset()),))
    assert (await s.client.get(f'/api/v1/attendance/leave-quotas/{qid}/review')).status_code == 403
    app.dependency_overrides[get_current_principal] = lambda: Principal(uid, 'test', other, frozenset({'leave:read','leave:write'}), scopes=(('self',frozenset()),))
    assert (await s.client.get(f'/api/v1/attendance/leave-quotas/{qid}/review')).status_code == 404
    r = await s.client.post(f'/api/v1/attendance/leave-quotas/{qid}/review',json={'preview_token':'0'*64,'historical_days':'1','reason':'test'})
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_confirmation_failure_rolls_back_amount_and_audit(completion, monkeypatch):
    from app.services import leave_reconciliation as service
    from app.services.leave_usage import LeaveUsageError
    s = completion; q = await quota(s, '5'); qid = q.id; await old_row(s)
    p = await preview(s, qid); original = service.confirm
    async def broken(*args):
        await original(*args)
        raise LeaveUsageError('隔离注入：写入后失败')
    monkeypatch.setattr(service, 'confirm', broken)
    assert (await confirm(s, qid, p)).status_code == 409
    await s.db.refresh(q); assert q.used_days == 0
    assert (await s.db.execute(select(func.count(LeaveQuotaReview.id)))).scalar_one() == 0


@pytest.mark.asyncio
async def test_review_and_new_reservation_cannot_overdraw(concurrent_requests):
    import asyncio
    from uuid import uuid4
    from app.models.system import User
    from app.models.attendance import LeaveQuota
    from tests.test_request_contract import DETAILS
    s = concurrent_requests; employee, _ = await s.login(); admin, _ = await s.login(is_admin=True)
    async with s.factory() as db:
        user = await db.get(User, s.uid); eid = user.employee_id
        q = LeaveQuota(employee_id=eid, leave_type='personal', year=2026, granted_days=1, used_days=0)
        db.add(q); await db.commit(); qid = q.id
    p = (await admin.get(f'/api/v1/attendance/leave-quotas/{qid}/review')).json()
    responses = await asyncio.gather(
        admin.post(f'/api/v1/attendance/leave-quotas/{qid}/review', json={'preview_token':p['preview_token'],'historical_days':'1','reason':'核对外部旧账'}),
        employee.post('/api/v1/my/requests',json={'request_type':'leave','title':'核对与预占并发','request_id':str(uuid4()),'detail':DETAILS['leave']}))
    assert sorted(r.status_code for r in responses) in ([200,409],[201,409]), [r.text for r in responses]
    async with s.factory() as db:
        q = await db.get(LeaveQuota,qid); assert q.used_days + q.reserved_days == 1
