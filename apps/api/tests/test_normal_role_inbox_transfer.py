"""管理员按实际可选人转交，接手人办理后在员工中心查收并标记抄送。"""
import pytest

from tests.rbac_client import patch_role
from tests.test_approval_canvas_runtime import canvas, end, review
from tests.test_flow_inbox import INBOX, send
from tests.test_hs02_sessions import accounts
from tests.test_normal_role_business_actions import confirm_actor, record
from tests.test_payroll_transactions import payroll_transactions
from tests.test_training_approval_flow import act, create
from tests.test_training_write_access import training_writer
from tests.training_approval_fixtures import publish_definition, training_flow_case


@pytest.mark.asyncio
async def test_manager_uses_listed_reviewer_and_employee_receives_notice_and_copy(training_flow_case):
    s = training_flow_case
    destination = s.tf_reviewer_id
    await publish_definition(s, canvas(send('remind', 'notify', destination), review('check', s.aid),
        send('copy', 'cc_or', destination, fields=['note']), end('end')))
    applicant_scope = await confirm_actor(s.tf_worker)
    submitted, payload = await create(s)
    iid = submitted.json()['instance_id']
    record('submit_training_application', submitted, applicant_scope)

    employee_scope = await confirm_actor(s.tf_reviewer)
    notice = await s.tf_reviewer.get(INBOX)
    assert notice.status_code == 200
    reminder, = notice.json()['rows']
    assert reminder['kind'] == 'notice' and not reminder['is_read']
    record('employee_reads_inbox', notice, employee_scope)

    grant = await patch_role(s.admin, s.rid, dict(permission_codes=['flow:manage_actions'],
        data_scope_type='company', field_visibility={'flow:view_other_sensitive':{'approval':'visible'}}))
    assert grant.status_code == 200
    manager, response = await s.login()
    assert response.status_code == 200
    manager_scope = await confirm_actor(manager)
    root = '/api/v1/flow/handling'
    listing = await manager.get(root, params={'status':'pending'})
    assert listing.status_code == 200 and iid in {i['id'] for i in listing.json()['items']}
    record('manager_lists_applications', listing, manager_scope)
    detail = await manager.get(f'{root}/{iid}')
    assert detail.status_code == 200
    task, = detail.json()['pending_nodes']
    assert 'transfer' in task['allowed_actions']
    record('manager_reads_application', detail, manager_scope)
    people = await manager.get(f'{root}/{iid}/assignees')
    assert people.status_code == 200
    option, = [person for person in people.json()['items'] if person['id'] == destination]
    assert set(option) == {'id', 'name'} and option['name']
    record('manager_selects_recipient', people, manager_scope)
    transfer = await manager.post(f"{root}/{iid}/tasks/{task['id']}/act", json={
        'action':'transfer', 'reason':'由负责培训的审批人核对报名。', 'target_user_id':option['id']})
    assert transfer.status_code == 200 and transfer.json()['status'] == 'pending'
    record('manager_transfers', transfer, manager_scope)
    approved = await act(s, iid)
    assert approved.status_code == 200 and approved.json()['status'] == 'approved'
    record('new_reviewer_approves', approved, employee_scope)
    rows = (await s.tf_reviewer.get(INBOX)).json()['rows']
    forwarded, = [r for r in rows if r['kind'] == 'copy']
    copy = await s.tf_reviewer.get(f"{INBOX}/{forwarded['id']}")
    assert copy.status_code == 200
    assert [(f['key'], f['value']) for f in copy.json()['fields']] == [('note', payload['detail']['note'])]
    record('employee_reads_copy', copy, employee_scope)
    marked = await s.tf_reviewer.post(f"{INBOX}/{forwarded['id']}/read")
    assert marked.status_code == 200 and marked.json() == {'is_read':True}
    flags = {r['id']:r['is_read'] for r in (await s.tf_reviewer.get(INBOX)).json()['rows']}
    assert flags == {forwarded['id']:True,reminder['id']:False}
    record('employee_marks_copy_read', marked, employee_scope)
