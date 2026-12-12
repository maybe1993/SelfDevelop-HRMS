"""请假证明使用合成小图片，覆盖实际申请、重提、审批和 HR 代录。"""
from decimal import Decimal
from struct import pack
from zlib import crc32, compress

import pytest
from sqlalchemy import select

from app.models.approval import FlowInstance
from app.models.attendance import LeaveRecord, LeaveType
from tests.test_approval_completion import act, completion, requests_sample, sample
from tests.test_hs02_sessions import accounts
from tests.test_leave_usage import quota


def png(value):
    def chunk(kind, data):
        return pack('>I', len(data)) + kind + data + pack('>I', crc32(kind + data))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', pack('>2I5B', 1,1,8,0,0,0,0))
            + chunk(b'IDAT', compress(bytes([0,value]))) + chunk(b'IEND', b''))


async def upload(s, value, employee=None):
    response = await s.client.post('/api/v1/leave-proofs',
        files={'file':('合成证明.png',png(value),'image/png')},
        data={'employee_id':str(employee)} if employee is not None else {})
    assert response.status_code == 201, response.text
    return response.json()['id']


async def require_document(s):
    kind = await s.db.scalar(select(LeaveType).where(LeaveType.key == 'personal'))
    kind.require_proof = True
    await s.db.commit()


@pytest.mark.asyncio
async def test_original_is_bound_to_one_application_and_assigned_review_and_hr_row(completion):
    s = completion
    q = await quota(s)
    await require_document(s)
    refused, _ = await s.create()
    assert refused.status_code == 409 and '证明' in refused.text
    first = await upload(s, 127)
    created, body = await s.create(detail={'proof_id':first})
    assert created.status_code == 201, created.text
    iid = created.json()['instance_id']
    repeated = await s.client.post('/api/v1/my/requests', json=body)
    assert repeated.status_code == 201 and repeated.json()['idempotent']
    dup, _ = await s.create(detail={'proof_id':first,'start_date':'2026-11-03','end_date':'2026-11-03'})
    assert dup.status_code == 409, dup.text
    await s.db.refresh(q)
    assert q.reserved_days == 1
    own = await s.client.get(f'/api/v1/my/requests/{iid}')
    assert own.json()['proof']['id'] == first and own.json()['require_proof']
    assert 'proof_id' not in own.json()['form']
    todo = await s.client.get('/api/v1/my/todo')
    task = next(r for r in todo.json() if r['instance_id'] == iid)
    assert task['proof']['id'] == first and 'proof_id' not in task['form']
    assert task['form']['leave_type'] == 'personal'
    assert task['leave_type_label'] == await s.db.scalar(select(LeaveType.name).where(LeaveType.key == 'personal'))
    approved = await act(s, iid)
    assert approved.status_code == 200, approved.text
    leaves = await s.client.get('/api/v1/attendance/leaves')
    assert any(r.get('proof') and r['proof']['id'] == first for r in leaves.json()['items'])
    original = await s.client.get(f'/api/v1/leave-proofs/{first}/download')
    assert original.status_code == 200 and original.content == png(127)


@pytest.mark.asyncio
async def test_resubmission_replaces_proof_and_retains_one_quota_reservation(completion):
    s = completion
    q = await quota(s)
    await require_document(s)
    first = await upload(s, 1)
    created, _ = await s.create(detail={'proof_id':first})
    assert created.status_code == 201, created.text
    iid = created.json()['instance_id']
    inst = await s.db.get(FlowInstance, iid)
    inst.reject_strategy = 'to_applicant'
    await s.db.commit()
    rejected = await act(s, iid, 'reject')
    assert rejected.status_code == 200, rejected.text
    second = await upload(s, 2)
    again = await s.client.post(f'/api/v1/my/requests/{iid}/resubmit', json={'detail':{'proof_id':second}})
    assert again.status_code == 200, again.text
    own = await s.client.get(f'/api/v1/my/requests/{iid}')
    assert own.json()['proof']['id'] == second
    await s.db.refresh(q)
    assert q.used_days == 0 and q.reserved_days == 1


@pytest.mark.asyncio
async def test_hr_half_hour_and_reinstatement_use_the_same_proof(completion):
    s = completion
    q = await quota(s)
    kind = await s.db.scalar(select(LeaveType).where(LeaveType.key == 'personal'))
    kind.balance_unit = 'hour'
    kind.balance_step = Decimal('.5')
    await require_document(s)
    eid = s.people[0].id
    body = dict(employee_id=eid, leave_type='personal', start_date='2026-11-02', end_date='2026-11-02',
                start_minute=780, end_minute=810, calculate_from_times=True)
    path = '/api/v1/attendance/leaves'
    assert (await s.client.post(path, json=body)).status_code == 409
    proof_id = await upload(s, 0, eid)
    saved = await s.client.post(path,json={**body,'proof_id':proof_id})
    assert saved.status_code == 201, saved.text
    rid = saved.json()['id']
    for state in ('cancelled','approved'):
        result = await s.client.patch(f'{path}/{rid}', json={'status':state})
        assert result.status_code == 200, result.text
    items = (await s.client.get(path)).json()['items']
    assert next(r for r in items if r['id']==rid)['proof']['id'] == proof_id
    await s.db.refresh(q)
    assert q.used_days == Decimal('.0625') and q.reserved_days == 0
