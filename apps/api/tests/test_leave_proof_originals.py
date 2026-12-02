"""合成请假证明在真实登录和角色范围下的检查，不使用实际员工原件。"""
import asyncio
from datetime import date
from types import SimpleNamespace
from uuid import UUID, uuid4
from zlib import compress, crc32

import pytest
import pytest_asyncio
from sqlalchemy import delete, select
from sqlalchemy.orm import undefer

from app.core.session import invalidate_sessions_for_users
from app.models.approval import ApprovalBusinessEffect, FlowActionLog, FlowInstance, FlowNodeInstance, FlowTemplate, FlowTemplateVersion
from app.models.attendance import LeaveRecord
from app.models.leave_proof import LeaveProof, LeaveProofDownload
from app.models.system import DataScopeRule, Department, Employee, Role, RolePermission, User, UserRole
from app.services.leave_proofs import READ, LeaveProofError, bind_proof, clear_instance_proof, require_bound_proof
from tests.test_hs02_sessions import accounts

ROOT = '/api/v1/leave-proofs'
pytestmark = pytest.mark.asyncio


def png():
    def chunk(kind, data):
        return len(data).to_bytes(4, 'big') + kind + data + crc32(kind + data).to_bytes(4, 'big')
    dimensions = b'\0\0\0\1' * 2
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', dimensions + bytes([8, 2, 0, 0, 0]))
            + chunk(b'IDAT', compress(bytes(4))) + chunk(b'IEND', b''))


def pdf():
    raw = bytearray(b'%PDF-1.4\n')
    offsets = []
    for idx, obj in enumerate([b'<< /Type /Catalog /Pages 2 0 R >>',
            b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
            b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 72 72] >>'], 1):
        offsets.append(len(raw))
        raw.extend(f'{idx} 0 obj\n'.encode() + obj + b'\nendobj\n')
    start = len(raw)
    raw.extend(b'xref\n0 4\n0000000000 65535 f \n')
    for offset in offsets:
        raw.extend(f'{offset:010d} 00000 n \n'.encode())
    raw.extend(f'trailer\n<< /Size 4 /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n'.encode())
    return bytes(raw)


def jpeg():
    # 1×1 灰阶图，直流系数与交流结束符各使用一个单比特码。
    def segment(marker, payload):
        return bytes([255, marker]) + (len(payload) + 2).to_bytes(2, 'big') + payload
    counts = bytes([1]) + bytes(15)
    quant = segment(0xDB, bytes([0]) + bytes([1]) * 64)
    frame = segment(0xC0, bytes([8, 0, 1, 0, 1, 1, 1, 0x11, 0]))
    tables = segment(0xC4, bytes([0]) + counts + bytes([0, 0x10]) + counts + bytes([0]))
    scan = segment(0xDA, bytes([1, 1, 0, 0, 63, 0]))
    return bytes([255, 216]) + quant + frame + tables + scan + bytes([63, 255, 217])


async def upload(client, name='证明.png', content=None, **fields):
    return await client.post(ROOT, files={'file': (name, png() if content is None else content)}, data=fields)


async def download(client, proof):
    return await client.get(f'{ROOT}/{proof}/download')


@pytest_asyncio.fixture
async def proof_roles(accounts):
    s = accounts
    admin, auth = await s.login(is_admin=True)
    assert auth.status_code == 200
    tag = 'lpr_' + uuid4().hex[:10]
    roles, ids, people, depts = {}, {}, {}, []
    flows, records, template, version = [], [], None, None
    clients = {}
    try:
        labels = {
            'worker': (['portal:access'], 'self', {}),
            'reviewer': (['portal:access'], 'self', {'flow:view_other_sensitive': {'approval':'visible'}}),
            'manager': (['flow:manage_actions'], 'dept', {'flow:view_other_sensitive': {'approval':'visible'}}),
            'hr': ([READ, 'leave:write'], 'dept', {}),
            'other': (['portal:access', 'leave:write'], 'dept', {}),
        }
        for label, (codes, scope, fields) in labels.items():
            saved = await admin.post('/api/v1/rbac/roles', json=dict(code=tag+label, name='合成'+label,
                data_scope_type=scope, permission_codes=codes, field_visibility=fields))
            assert saved.status_code == 201, saved.text
            roles[label] = saved.json()['id']
        async with s.factory() as db:
            password_hash = (await db.get(User, s.uid)).password_hash
            for n in range(2):
                dept = Department(code=tag+str(n), name='合成部门')
                db.add(dept)
                await db.flush()
                depts.append(dept.id)
            for label in labels:
                emp = Employee(employee_no=tag+label, name='合成员工', department_id=depts[label == 'other'], status='active')
                db.add(emp)
                await db.flush()
                people[label] = emp.id
                user = User(username=tag+label, employee_id=emp.id, status='active',
                            must_change_password=False, password_hash=password_hash)
                db.add(user)
                await db.flush()
                ids[label] = user.id
                db.add(UserRole(user_id=user.id, role_id=roles[label]))
            tmpl = FlowTemplate(business_type=tag, name='合成证明归属')
            db.add(tmpl)
            await db.flush()
            template = tmpl.id
            v = FlowTemplateVersion(template_id=template, version=1, definition={'nodes':[{'id':'review','type':'approval'}]})
            db.add(v)
            await db.flush()
            version = v.id
            for idx in range(2):
                f = FlowInstance(business_type='leave', business_id=tag+str(idx), template_version_id=version,
                    applicant_id=ids['worker'], status='pending', current_node_key='review',
                    form_snapshot={'applicant_employee_id':people['worker'],'reason':'合成资料'},
                    idempotency_key=tag+str(idx))
                db.add(f)
                await db.flush()
                flows.append(f.id)
                node = FlowNodeInstance(instance_id=f.id, node_key='review', node_type='approval', name='审批',
                    assignee_id=ids['reviewer'], status='pending', dedup_key=tag+str(idx))
                db.add(node)
            for label in ['worker','other']:
                leave = LeaveRecord(employee_id=people[label], leave_type='personal', start_date=date(2026,11,1),
                                    end_date=date(2026,11,1), status='approved')
                db.add(leave)
                await db.flush()
                records.append(leave.id)
            await db.commit()
        for label in labels:
            client = s.client()
            response = await client.post('/api/v1/auth/login', json={'username':tag+label,'password':s.password})
            assert response.status_code == 200
            client.headers['X-CSRF-Token'] = client.cookies.get('csrf_token')
            assert not (await client.get('/api/v1/auth/me')).json()['is_super']
            clients[label] = client
        yield SimpleNamespace(s=s, admin=admin, people=people, ids=ids, roles=roles, flows=flows, records=records,
                              **clients)
    finally:
        await invalidate_sessions_for_users(s.redis, ids.values())
        async with s.factory() as db:
            docs = select(LeaveProof.id).where(LeaveProof.employee_id.in_(people.values()))
            await db.execute(delete(LeaveProofDownload).where(LeaveProofDownload.proof_id.in_(docs)))
            await db.execute(delete(LeaveProof).where(LeaveProof.employee_id.in_(people.values())))
            await db.execute(delete(ApprovalBusinessEffect).where(ApprovalBusinessEffect.instance_id.in_(flows)))
            await db.execute(delete(FlowActionLog).where(FlowActionLog.instance_id.in_(flows)))
            await db.execute(delete(FlowNodeInstance).where(FlowNodeInstance.instance_id.in_(flows)))
            await db.execute(delete(FlowInstance).where(FlowInstance.id.in_(flows)))
            await db.execute(delete(LeaveRecord).where(LeaveRecord.employee_id.in_(people.values())))
            if version is not None:
                await db.execute(delete(FlowTemplateVersion).where(FlowTemplateVersion.id == version))
            if template is not None:
                await db.execute(delete(FlowTemplate).where(FlowTemplate.id == template))
            for model, column, values in [(UserRole,UserRole.user_id,ids), (User,User.id,ids),
                    (RolePermission,RolePermission.role_id,roles), (DataScopeRule,DataScopeRule.role_id,roles),
                    (Role,Role.id,roles), (Employee,Employee.id,people)]:
                await db.execute(delete(model).where(column.in_(values.values())))
            await db.execute(delete(Department).where(Department.id.in_(depts)))
            await db.commit()


@pytest.mark.parametrize('name,original,media', [
    ('证明.pdf', pdf(), 'application/pdf'), ('证明.jpeg', jpeg(), 'image/jpeg'), ('证明.png', png(), 'image/png')])
async def test_employee_original_downloaded_unchanged_and_logged(proof_roles, name, original, media):
    c = proof_roles
    response = await upload(c.worker,name,original)
    assert response.status_code == 201, response.text
    doc = response.json()
    assert doc == dict(id=doc['id'], filename=name, media_type=media, size_bytes=len(original))
    own = await download(c.worker,doc['id'])
    assert own.status_code == 200 and own.content == original and own.headers['content-type'] == media
    assert 'no-store' in own.headers['cache-control'] and 'attachment' in own.headers['content-disposition']
    for client in [c.hr, c.other, c.reviewer]:
        assert (await download(client,doc['id'])).status_code == 404
    async with c.s.factory() as db:
        log = (await db.scalars(select(LeaveProofDownload).where(LeaveProofDownload.proof_id==UUID(doc['id'])))).one()
        assert log.user_id == c.ids['worker'] and log.access_as == 'employee'


async def test_upload_rejects_invalid_files_foreign_employee_and_oversize(proof_roles):
    c = proof_roles
    for name, data in [('假名.png',pdf()),('残缺.png',png()[:-5]),('证明.docx',b'xx'),('空白.pdf',b'')]:
        assert (await upload(c.worker,name,data)).status_code == 422
    assert (await upload(c.worker,'证明.pdf',b'x'*(5*1024*1024+1))).status_code == 413
    assert (await upload(c.worker,employee_id=str(c.people['other']))).status_code == 403
    assert (await upload(c.other,employee_id=str(c.people['worker']))).status_code == 403
    assert (await upload(c.hr,employee_id=str(c.people['other']))).status_code == 404
    async with c.s.factory() as db:
        assert not (await db.scalars(select(LeaveProof.id).where(LeaveProof.employee_id.in_(c.people.values())))).all()


async def test_current_approver_can_see_until_their_own_node_is_processed(proof_roles):
    c = proof_roles
    doc = (await upload(c.worker)).json()['id']
    async with c.s.factory() as db:
        await bind_proof(db, doc, employee_id=c.people['worker'], instance_id=c.flows[0])
        await db.commit()
    assert (await download(c.reviewer,doc)).content == png()
    assert (await download(c.hr,doc)).content == png()
    assert (await download(c.other,doc)).status_code == 404
    todos = (await c.reviewer.get('/api/v1/my/todo')).json()
    node = next(r['node_id'] for r in todos if r['instance_id'] == c.flows[0])
    handled = await c.reviewer.post(f'/api/v1/my/todo/{node}/act',json={'action':'reject','comment':'合成核对'})
    assert handled.status_code == 200, handled.text
    assert (await download(c.reviewer,doc)).status_code == 404
    assert (await download(c.worker,doc)).content == (await download(c.hr,doc)).content == png()


async def test_manual_record_scope_and_active_proof_cannot_cross_applications(proof_roles):
    c = proof_roles
    doc = (await upload(c.hr, employee_id=str(c.people['worker']))).json()['id']
    assert (await download(c.hr,doc)).content == png()
    assert (await download(c.worker,doc)).content == png()
    async with c.s.factory() as db:
        for bad in [dict(employee_id=c.people['other'], leave_record_id=c.records[1]),
                    dict(employee_id=c.people['worker'], leave_record_id=c.records[1])]:
            with pytest.raises(LeaveProofError):
                await bind_proof(db,doc,**bad)
        await bind_proof(db,doc,employee_id=c.people['worker'],leave_record_id=c.records[0])
        await bind_proof(db,doc,employee_id=c.people['worker'],leave_record_id=c.records[0])
        await require_bound_proof(db,doc,employee_id=c.people['worker'],leave_record_id=c.records[0])
        with pytest.raises(LeaveProofError):
            await bind_proof(db,doc,employee_id=c.people['worker'],instance_id=c.flows[0])
        await db.commit()
    assert (await download(c.reviewer,doc)).status_code == 404
    assert (await download(c.other,doc)).status_code == 404


async def test_replace_and_remove_keep_history_and_deny_old_downloads(proof_roles):
    c = proof_roles
    old = (await upload(c.worker)).json()['id']
    new = (await upload(c.worker,'申请.pdf',pdf())).json()['id']
    target = dict(employee_id=c.people['worker'],instance_id=c.flows[0])
    async with c.s.factory() as db:
        await bind_proof(db,old,**target)
        await bind_proof(db,new,**target)
        with pytest.raises(LeaveProofError):
            await require_bound_proof(db,old,**target)
        with pytest.raises(LeaveProofError):
            await bind_proof(db,old,**target)
        await db.commit()
    for client in [c.worker,c.hr,c.reviewer]:
        assert (await download(client,old)).status_code == 404
        assert (await download(client,new)).content == pdf()
    async with c.s.factory() as db:
        await clear_instance_proof(db,**target)
        await db.commit()
        history = (await db.scalars(select(LeaveProof).where(LeaveProof.instance_id==c.flows[0])
                                   .options(undefer(LeaveProof.content)))).all()
        assert len(history) == 2 and not any(r.active for r in history)
        assert {r.content for r in history} == {pdf(),png()}
    assert (await download(c.reviewer,new)).status_code == 404


async def test_concurrent_binding_one_original_only_used_once(proof_roles):
    c = proof_roles
    doc = (await upload(c.worker)).json()['id']
    async def attach(flow):
        async with c.s.factory() as db:
            try:
                await bind_proof(db,doc,employee_id=c.people['worker'],instance_id=flow)
                await db.commit()
                return True
            except LeaveProofError:
                await db.rollback()
                return False
    assert sorted(await asyncio.gather(*(attach(flow) for flow in c.flows))) == [False, True]
    async with c.s.factory() as db:
        stored = await db.get(LeaveProof, UUID(doc))
        assert stored.active and stored.instance_id in c.flows


async def test_current_reviewer_reads_proof_without_other_sensitive_field_permission(proof_roles):
    from tests.rbac_client import patch_role
    c = proof_roles
    changed = await patch_role(c.admin, c.roles['reviewer'], {'field_visibility': {}})
    assert changed.status_code == 200, changed.text
    async with c.s.factory() as db:
        username = (await db.get(User, c.ids['reviewer'])).username
    authenticated = await c.reviewer.post('/api/v1/auth/login',json={'username':username,'password':c.s.password})
    assert authenticated.status_code == 200
    c.reviewer.headers['X-CSRF-Token'] = c.reviewer.cookies.get('csrf_token')
    doc = (await upload(c.worker)).json()['id']
    async with c.s.factory() as db:
        await bind_proof(db, doc, employee_id=c.people['worker'], instance_id=c.flows[0])
        await db.commit()
    row = next(r for r in (await c.reviewer.get('/api/v1/my/todo')).json() if r['instance_id']==c.flows[0])
    assert row['content_hidden'] and not row['can_act']
    assert (await download(c.reviewer,doc)).content == png()
    denied = await c.reviewer.post(f"/api/v1/my/todo/{row['node_id']}/act", json={'action':'approve'})
    assert denied.status_code == 403
    ended = await c.admin.post(f'/api/v1/flow/instances/{c.flows[0]}/terminate', json={'reason':'合成节点结束核对'})
    assert ended.status_code == 200, ended.text
    assert (await download(c.reviewer,doc)).status_code == 404


async def test_hr_department_changes_take_effect_with_existing_login(proof_roles):
    c = proof_roles
    doc = (await upload(c.worker)).json()['id']
    async with c.s.factory() as db:
        await bind_proof(db, doc, employee_id=c.people['worker'], leave_record_id=c.records[0])
        await db.commit()
    assert (await download(c.hr,doc)).content == png()
    async with c.s.factory() as db:
        other = await db.get(Employee,c.people['other'])
        hr = await db.get(Employee,c.people['hr'])
        hr.department_id = other.department_id
        await db.commit()
    assert (await c.hr.get('/api/v1/auth/me')).status_code == 200
    assert (await download(c.hr,doc)).status_code == 404
    assert (await download(c.worker,doc)).content == png()

@pytest.mark.parametrize('visibility', ['required', 'hidden', 'unknown'])
async def test_step_proof_receipt_and_manager_submission_status_are_separate(proof_roles, visibility):
    c = proof_roles
    iid, missing = c.flows
    uploaded = await upload(c.worker)
    assert uploaded.status_code == 201
    doc = uploaded.json()['id']
    async with c.s.factory() as db:
        current = await db.get(FlowInstance, iid)
        pending = await db.get(FlowInstance, missing)
        current.form_snapshot = {**current.form_snapshot, 'proof_id':doc}
        # 另一单的编号不能作为本单已提交的凭据。
        pending.form_snapshot = {**pending.form_snapshot, 'proof_id':doc}
        version = await db.get(FlowTemplateVersion, current.template_version_id)
        policy = {'proof_id':{'mode':'readonly', 'required':True}} if visibility == 'required' else {}
        version.definition = {'nodes':[{'id':'review', 'type':'approval', 'field_access':policy}]
                              if visibility != 'unknown' else []}
        await bind_proof(db, doc, employee_id=c.people['worker'], instance_id=iid)
        await db.commit()
    path = '/api/v1/flow/handling'
    manager_view = await c.manager.get(f'{path}/{iid}')
    assert manager_view.status_code == 200
    managed, = manager_view.json()['pending_nodes']
    mine = (await c.reviewer.get('/api/v1/my/todo')).json()
    assigned = next(r for r in mine if r['instance_id'] == iid)
    assert 'proof_id' not in assigned['form'] and manager_view.json()['form'] == {}
    assert doc not in manager_view.text and '证明.png' not in manager_view.text
    assert (await download(c.manager, doc)).status_code == 404
    if visibility != 'required':
        assert 'proof_submitted' not in assigned and 'proof_submitted' not in managed
        assert 'proof' not in assigned and 'proof' not in managed
        assert (await download(c.reviewer, doc)).status_code == 404
        return
    assert managed['proof_submitted'] is True and 'proof' not in managed
    assert assigned['proof_submitted'] is True and assigned['proof']['id'] == doc
    assert (await download(c.reviewer, doc)).content == png()
    bad = next(r for r in mine if r['instance_id'] == missing)
    assert bad['proof_submitted'] is False and 'proof' not in bad
    denied = await c.reviewer.post(f"/api/v1/my/todo/{bad['node_id']}/act", json={'action':'approve'})
    assert denied.status_code == 422 and '证明' in denied.text
    again = (await c.manager.get(f'{path}/{missing}')).json()['pending_nodes']
    assert len(again) == 1 and again[0]['proof_submitted'] is False
