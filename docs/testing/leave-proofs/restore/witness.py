"""只在两份命名的隔离库上检查请假证明、绑定和下载记录。"""
import asyncio
from datetime import date
from hashlib import sha256
import json
import os
import sys

from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.orm import undefer

from app.core.config import get_settings
from app.core.db import dispose_engine, get_sessionmaker
from app.core.security import hash_password
from app.main import app
from app.models.attendance import LeaveRecord
from app.models.leave_proof import LeaveProof, LeaveProofDownload
from app.models.system import Employee, Permission, Role, RolePermission, User, UserRole
from app.services.leave_proofs import bind_proof, checked_bytes
from tests.test_leave_proof_originals import download, jpeg, pdf, png, upload


async def browser(username):
    client = AsyncClient(transport=ASGITransport(app=app), base_url='https://isolated',
                         headers={'Origin':'https://isolated'})
    result = await client.post('/api/v1/auth/login', json=dict(username=username, password=os.environ['PROOF_SAMPLE_PASSWORD']))
    assert result.status_code == 200, result.status_code
    client.headers['X-CSRF-Token'] = client.cookies.get('csrf_token')
    return client


async def main(mode):
    expected_db = {'seed':'isolated', 'verify':'isolated_proofs_restored'}[mode]
    assert get_settings().DATABASE_URL.rsplit('/',1)[-1] == expected_db
    data = {'合成甲.pdf':pdf(), '合成乙.jpg':jpeg(), '合成丙.png':png()}
    factory = get_sessionmaker()
    if mode == 'seed':
        async with factory() as db:
            role = Role(code='proofself', name='合成员工', data_scope_type='self', status='active')
            db.add(role)
            perm = await db.scalar(select(Permission).where(Permission.code == 'portal:access'))
            if not perm:
                perm = Permission(code='portal:access', name='员工自助', module='portal')
                db.add(perm)
            await db.flush()
            db.add(RolePermission(role_id=role.id,permission_id=perm.id))
            password_hash = hash_password(os.environ['PROOF_SAMPLE_PASSWORD'])
            for n, name in enumerate(['proof_worker','proof_other']):
                emp = Employee(employee_no=name, name='合成还原员工', status='active')
                db.add(emp)
                await db.flush()
                user = User(username=name, employee_id=emp.id, password_hash=password_hash,
                            must_change_password=False, status='active')
                db.add(user)
                await db.flush()
                db.add(UserRole(user_id=user.id, role_id=role.id))
                if n == 0:
                    employee_id = emp.id
                    leave = LeaveRecord(employee_id=emp.id, leave_type='personal', start_date=date(2026,11,2),
                                        end_date=date(2026,11,2), status='approved')
                    db.add(leave)
                    await db.flush()
                    leave_id = leave.id
            await db.commit()
        owner = await browser('proof_worker')
        try:
            for name, raw in data.items():
                response = await upload(owner,name,raw)
                assert response.status_code == 201
                proof_id = response.json()['id']
                assert (await download(owner,proof_id)).content == raw
                if name != '合成丙.png':
                    async with factory() as db:
                        await bind_proof(db, proof_id, employee_id=employee_id, leave_record_id=leave_id)
                        await db.commit()
        finally:
            await owner.aclose()
    async with factory() as db:
        docs = (await db.scalars(select(LeaveProof).options(undefer(LeaveProof.content))
                                 .order_by(LeaveProof.filename))).all()
        logs = (await db.scalars(select(LeaveProofDownload).order_by(LeaveProofDownload.id))).all()
        assert len(docs) == len(logs) == 3
        assert {doc.filename for doc in docs} == set(data)
        assert {row.proof_id for row in logs} == {doc.id for doc in docs}
        assert {row.access_as for row in logs} == {'employee'}
        assert len({doc.employee_id for doc in docs}) == 1
        assert len({doc.uploaded_by for doc in docs} | {row.user_id for row in logs}) == 1
        expected_active = {'合成甲.pdf':False,'合成乙.jpg':True,'合成丙.png':True}
        assert {doc.filename:doc.active for doc in docs} == expected_active
        assert len({doc.leave_record_id for doc in docs if doc.filename!='合成丙.png'}) == 1
        assert all((doc.leave_record_id is None) == (doc.filename=='合成丙.png') for doc in docs)
        entries = []
        for doc in docs:
            assert checked_bytes(doc) == data[doc.filename]
            entries.append([str(doc.id),doc.employee_id,doc.uploaded_by,doc.filename,doc.media_type,doc.size_bytes,
                            doc.sha256,doc.active,doc.leave_record_id,doc.instance_id,doc.created_at.isoformat()])
        entries.extend([[row.id,str(row.proof_id),row.user_id,row.access_as,row.created_at.isoformat()] for row in logs])
        signature = sha256(json.dumps(entries,ensure_ascii=False).encode()).hexdigest()
        use = [(str(doc.id),doc.filename,doc.active) for doc in docs]
    if mode == 'verify':
        owner = await browser('proof_worker')
        other = await browser('proof_other')
        try:
            for proof_id, name, active in use:
                assert (await download(other,proof_id)).status_code == 404
                own = await download(owner,proof_id)
                if active:
                    assert own.status_code == 200 and own.content == data[name]
                else:
                    assert own.status_code == 404
        finally:
            await owner.aclose()
            await other.aclose()
        async with factory() as db:
            current_logs = (await db.scalars(select(LeaveProofDownload))).all()
            assert len(current_logs) == 5
    await dispose_engine()
    print('PROOF_RESTORE_WITNESS '+json.dumps(dict(mode=mode,documents=3,original_download_records=3,signature=signature)))


asyncio.run(main(sys.argv[1]))
