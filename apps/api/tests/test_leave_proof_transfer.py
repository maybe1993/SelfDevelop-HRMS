"""在服务器隔离库用同一未完结请假单核对转交前后的证明原件权限。"""

from hashlib import sha256
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, select, text

from app.models.approval import FlowActionLog, FlowInstance, FlowNodeInstance, FlowTemplate, FlowTemplateVersion
from app.models.leave_proof import LeaveProof, LeaveProofDownload
from app.models.system import Employee, User
from app.services.leave_proofs import READ
from tests.rbac_client import patch_role
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_leave_proof_originals import download, png, proof_roles, upload  # noqa: F401
from tests.test_request_contract import DETAILS, concurrent_requests  # noqa: F401


HANDLING = '/api/v1/flow/handling'
DISCLOSURE = {'flow:view_other_sensitive': {'approval': 'visible'}}


def body(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


async def login_as(sample, username):
    client = sample.client()
    response = await client.post('/api/v1/auth/login', json={'username': username, 'password': sample.password})
    assert response.status_code == 200, response.text
    client.headers['X-CSRF-Token'] = client.cookies['csrf_token']
    return client


async def todos(client, instance_id):
    return [row for row in body(await client.get('/api/v1/my/todo')) if row['instance_id'] == instance_id]


async def source_state(sample, iid, proof_id):
    async with sample.factory() as db:
        await db.execute(text('SET TRANSACTION READ ONLY'))
        queries = {
            'proof': select(LeaveProof.__table__).where(LeaveProof.id == proof_id),
            'downloads': select(LeaveProofDownload.__table__).where(LeaveProofDownload.proof_id == proof_id)
                .order_by(LeaveProofDownload.id),
            'instance': select(FlowInstance.__table__).where(FlowInstance.id == iid),
            'nodes': select(FlowNodeInstance.__table__).where(FlowNodeInstance.instance_id == iid)
                .order_by(FlowNodeInstance.id),
            'actions': select(FlowActionLog.__table__).where(FlowActionLog.instance_id == iid)
                .order_by(FlowActionLog.id),
        }
        return {name: (await db.execute(query)).all() for name, query in queries.items()}


def assert_denied(response, original):
    assert response.status_code == 404, response.text
    assert response.content != original
    assert 'content-disposition' not in response.headers
    assert response.json()['code'] == 'NOT_FOUND'


def assert_original(response, original):
    assert response.status_code == 200, response.text
    assert response.content == original
    assert response.headers['content-type'] == 'image/png'
    assert 'attachment' in response.headers['content-disposition']
    assert 'no-store' in response.headers['cache-control']


@pytest.mark.asyncio
@pytest.mark.parametrize('manager_moved', [False, True], ids=['normal-transfer', 'manager-changed-department'])
async def test_pending_leave_proof_download_follows_actual_approver_after_transfer(
    proof_roles, concurrent_requests, manager_moved,
):
    roles, sample = proof_roles, concurrent_requests
    applicant, logged = await sample.login()
    assert logged.status_code == 200, logged.text
    employee = body(await applicant.get('/api/v1/auth/me'))
    approver_a = roles.reviewer
    approver_a_profile = body(await approver_a.get('/api/v1/auth/me'))
    approver_a_cookie = approver_a.cookies['session_id']
    manager = roles.manager
    manager_profile = body(await manager.get('/api/v1/auth/me'))

    # 已有夹具建立的普通账号 B 与 A 采用同样的审批字段权限，纳入这次合成部门。
    approver_b_name = body(await roles.other.get('/api/v1/auth/me'))['username']
    body(await patch_role(roles.admin, roles.roles['other'], {
        'permission_codes': ['portal:access'], 'data_scope_type': 'self', 'field_visibility': DISCLOSURE,
    }))
    async with sample.factory.begin() as db:
        applicant_user = await db.get(User, sample.uid)
        applicant_row = await db.get(Employee, applicant_user.employee_id)
        reviewer_row = await db.get(Employee, roles.people['reviewer'])
        replacement_row = await db.get(Employee, roles.people['other'])
        assert applicant_row.employee_no.startswith('REQ-') and applicant_row.id == employee['employee_id']
        assert reviewer_row.employee_no.startswith('lpr_') and replacement_row.employee_no.startswith('lpr_')
        other_department = replacement_row.department_id
        assert other_department != reviewer_row.department_id
        applicant_row.department_id = replacement_row.department_id = reviewer_row.department_id
        version = await db.scalar(select(FlowTemplateVersion).join(
            FlowTemplate, FlowTemplate.id == FlowTemplateVersion.template_id,
        ).where(FlowTemplate.business_type == 'leave', FlowTemplate.name == '并发申请模板'))
        version.definition = {'nodes': [
            {'id': 'review', 'name': '证明核对', 'type': 'approval',
             'approver_rule': {'type': 'specified_user', 'user_ids': [roles.ids['reviewer']]},
             'field_access': {'proof_id': {'mode': 'readonly', 'required': True}}},
            {'id': 'end', 'type': 'end'},
        ], 'config': {'auto_pass_same_person': False, 'auto_pass_approved': False}}
    approver_b = await login_as(sample, approver_b_name)
    approver_b_profile = body(await approver_b.get('/api/v1/auth/me'))
    assert approver_a_profile['user_id'] == roles.ids['reviewer']
    assert approver_b_profile['user_id'] == roles.ids['other']
    for profile in (approver_a_profile, approver_b_profile):
        assert profile['is_super'] is False and READ not in profile['permissions']
        assert 'portal:access' in profile['permissions']
        assert profile['field_visibility']['flow:view_other_sensitive']['approval'] == 'visible'
    assert manager_profile['user_id'] == roles.ids['manager'] and manager_profile['is_super'] is False
    assert not manager_profile['data_scope_unrestricted'] and 'flow:manage_actions' in manager_profile['permissions']
    assert READ not in manager_profile['permissions']

    original = png()
    doc = body(await upload(applicant, '合成转交证明.png', original), 201)
    proof_id = UUID(doc['id'])
    try:
        created = body(await applicant.post('/api/v1/my/requests', json={
            'request_type': 'leave', 'title': '同一张演示请假单转交', 'request_id': str(uuid4()),
            'detail': {**DETAILS['leave'], 'proof_id': doc['id']},
        }), 201)
        assert created['status'] == 'pending'
        iid = created['instance_id']
        path = f'{HANDLING}/{iid}'
        [old_task] = await todos(approver_a, iid)
        assert old_task['proof_submitted'] and old_task['proof'] == doc
        assert 'proof_id' not in old_task['form']
        assert await todos(approver_b, iid) == []
        initial = await source_state(sample, iid, proof_id)
        [source] = initial['proof']
        assert (source.employee_id, source.instance_id, source.active, source.uploaded_by) == (
            employee['employee_id'], iid, True, employee['user_id'],
        )
        assert source.leave_record_id is None and source.content == original
        assert source.sha256 == sha256(original).hexdigest() and initial['downloads'] == []

        assert_original(await download(approver_a, doc['id']), original)
        a_read = await source_state(sample, iid, proof_id)
        [a_download] = a_read['downloads']
        assert (a_download.user_id, a_download.access_as) == (roles.ids['reviewer'], 'approver')
        assert_denied(await download(approver_b, doc['id']), original)
        assert await source_state(sample, iid, proof_id) == a_read

        visible = body(await manager.get(path))
        [managed] = visible['pending_nodes']
        assert (managed['id'], managed['assignee_id']) == (old_task['node_id'], roles.ids['reviewer'])
        assert 'transfer' in managed['allowed_actions'] and managed['proof_submitted'] is True
        assert 'proof' not in managed
        choices = body(await manager.get(path + '/assignees'))
        [target] = [person for person in choices['items'] if person['id'] == roles.ids['other']]
        operation = f"{path}/tasks/{managed['id']}/act"
        decision = {'action': 'transfer', 'target_user_id': target['id'], 'reason': '演示请假证明由接任审批人继续核对'}
        if manager_moved:
            # 调动在办理前已完成。管理员仍然可以登录，但已不负责这个部门。
            async with sample.factory.begin() as db:
                person = await db.get(Employee, roles.people['manager'])
                assert person.employee_no.startswith('lpr_') and person.department_id != other_department
                person.department_id = other_department
            assert body(await manager.get('/api/v1/auth/me'))['user_id'] == roles.ids['manager']
            assert (await manager.get(path)).status_code == 404
            denied = await manager.post(operation, json=decision)
            assert denied.status_code == 404 and 'proof' not in denied.json()
            reader = await login_as(sample, approver_a_profile['username'])
            assert reader.cookies['session_id'] != approver_a_cookie
            assert await todos(reader, iid) == [old_task]
            assert await todos(await login_as(sample, approver_b_name), iid) == []
            assert await source_state(sample, iid, proof_id) == a_read
            return
        change = body(await manager.post(operation, json=decision))
        assert (change['instance_id'], change['status']) == (iid, 'pending')
        after_transfer = await source_state(sample, iid, proof_id)
        assert after_transfer['proof'] == initial['proof'] and after_transfer['downloads'] == [a_download]
        [inst] = after_transfer['instance']
        assert inst.status == 'pending' and inst.finished_at is None
        [retired, current] = after_transfer['nodes']
        assert (retired.id, retired.assignee_id, retired.status) == (managed['id'], roles.ids['reviewer'], 'transferred')
        assert (current.assignee_id, current.node_key, current.status) == (target['id'], retired.node_key, 'pending')
        assert current.id != retired.id
        assert after_transfer['actions'][:-1] == a_read['actions']
        transfer_log = after_transfer['actions'][-1]
        assert (transfer_log.action, transfer_log.actor_id, transfer_log.node_instance_id, transfer_log.form_snapshot) == (
            'transfer', roles.ids['manager'], retired.id, {'target': target['id']},
        )

        assert approver_a.cookies['session_id'] == approver_a_cookie
        assert body(await approver_a.get('/api/v1/auth/me')) == approver_a_profile
        assert_denied(await download(approver_a, doc['id']), original)
        assert approver_a.cookies['session_id'] == approver_a_cookie
        assert await todos(approver_a, iid) == []
        assert await source_state(sample, iid, proof_id) == after_transfer

        recipient = await login_as(sample, approver_b_name)
        assert recipient.cookies['session_id'] != approver_b.cookies['session_id']
        assert body(await recipient.get('/api/v1/auth/me')) == approver_b_profile
        [task] = await todos(recipient, iid)
        assert task['node_id'] == current.id and task['proof_submitted'] and task['proof'] == doc
        assert 'proof_id' not in task['form']
        assert_original(await download(recipient, doc['id']), original)
        after_b = await source_state(sample, iid, proof_id)
        [recorded_a, b_download] = after_b['downloads']
        assert recorded_a == a_download
        assert (b_download.user_id, b_download.access_as) == (roles.ids['other'], 'approver')
        assert after_b == {**after_transfer, 'downloads': [a_download, b_download]}

        applicant_reader, fresh = await sample.login()
        assert fresh.status_code == 200
        assert applicant_reader.cookies['session_id'] != applicant.cookies['session_id']
        own = body(await applicant_reader.get(f'/api/v1/my/requests/{iid}'))
        assert own['instance_id'] == iid and own['status'] == 'pending' and own['proof'] == doc
        assert_original(await download(applicant_reader, doc['id']), original)
        final = await source_state(sample, iid, proof_id)
        [recorded_a, recorded_b, employee_download] = final['downloads']
        assert (employee_download.user_id, employee_download.access_as) == (employee['user_id'], 'employee')
        assert (recorded_a, recorded_b) == (a_download, b_download)
        assert final == {**after_transfer, 'downloads': [a_download, b_download, employee_download]}
    finally:
        async with sample.factory.begin() as db:
            await db.execute(delete(LeaveProofDownload).where(LeaveProofDownload.proof_id == proof_id))
            await db.execute(delete(LeaveProof).where(LeaveProof.id == proof_id,
                                                     LeaveProof.employee_id == employee['employee_id']))
