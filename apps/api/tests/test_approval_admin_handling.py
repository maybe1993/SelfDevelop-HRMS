"""在服务器以实际角色检查管理员办理、加签、缺负责人和业务预占。"""
import pytest
from sqlalchemy import select

from app.models.approval import FlowTemplate, FlowTemplateVersion, FlowNodeInstance
from app.models.system import Department, Employee, User
from tests.rbac_client import patch_role
from tests.test_approval_completion import completion
from tests.test_approval_field_visibility import approval_state, historical_request, protected_workflow
from tests.test_canvas_approval_rework import apply, check_held, flow, pending, step, vote
from tests.test_hs01_scope import sample
from tests.test_hs02_sessions import accounts
from tests.test_leave_usage import quota
from tests.test_payroll_transactions import payroll_transactions
from tests.test_request_contract import requests_sample
from tests.test_salary_adjust_business_flow import basis, salary_case, submit
from tests.test_training_approval_flow import assert_approved, reservations
from tests.test_training_write_access import training_writer
from tests.training_approval_fixtures import flow_state, training_flow_case

BASE = "/api/v1/flow/handling"
PERMISSION = "flow:manage_actions"


async def admin_action(s, iid, node_id, action, target=None, client=None):
    body = {"action": action, "reason": "已核对申请和相关人员"}
    if target is not None:
        body["target_user_id"] = target
    return await (client or s.admin).post(f"{BASE}/{iid}/tasks/{node_id}/act", json=body)


def department():
    return {"id": "部门", "name": "部门负责人审批", "type": "approval", "empty_action": "auto_skip",
            "approver_rule": {"type": "department_manager"}}


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["add_before", "add_after"])
async def test_added_reviewer_and_original_both_vote_without_double_count(training_flow_case, action):
    s = training_flow_case
    iid = await apply(s, flow(step("培训", s.tf_reviewer_id)))
    initial = (await pending(s, iid))["培训", s.tf_reviewer_id]
    response = await admin_action(s, iid, initial, action, target=s.aid)
    assert response.status_code == 200, response.text
    first, second = (s.aid, s.tf_reviewer_id) if action == "add_before" else (s.tf_reviewer_id, s.aid)
    assert set(await pending(s, iid)) == {("培训", first)}
    assert (await admin_action(s, iid, initial, "approve")).status_code == 404
    await vote(s, iid, "培训", first, "approve", "pending")
    await check_held(s, iid)
    assert set(await pending(s, iid)) == {("培训", second)}
    await vote(s, iid, "培训", second, "approve", "approved")
    await assert_approved(s, iid, s.tf_plans[0])
    history = (await s.admin.get(f"{BASE}/{iid}")).json()["timeline"]
    assert any(row["action"] == action and row["actor_name"] and row["target_name"] for row in history)
    assert any(row["action"] == "sign_approve" for row in history)


@pytest.mark.asyncio
async def test_admin_vote_is_one_seat_and_a_different_person_still_has_to_vote(training_flow_case):
    s = training_flow_case
    iid = await apply(s, flow(step("会签", s.aid, s.tf_reviewer_id, mode="all")))
    original = (await pending(s, iid))["会签", s.aid]
    response = await admin_action(s, iid, original, "approve")
    assert response.status_code == 200 and response.json()["status"] == "pending"
    await check_held(s, iid)
    other = (await pending(s, iid))["会签", s.tf_reviewer_id]
    assert (await admin_action(s, iid, other, "approve")).status_code == 404
    view = (await s.admin.get(f"{BASE}/{iid}")).json()
    assert "approve" not in view["pending_nodes"][0]["allowed_actions"]
    await vote(s, iid, "会签", s.tf_reviewer_id, "approve", "approved")
    await assert_approved(s, iid, s.tf_plans[0])


@pytest.mark.asyncio
async def test_transfer_replaces_old_todo_and_returns_to_actual_reviewer(training_flow_case):
    s = training_flow_case
    iid = await apply(s, flow(step("主管", s.tf_reviewer_id), step("培训", s.tf_reviewer_id)))
    old = (await pending(s, iid))["主管", s.tf_reviewer_id]
    response = await admin_action(s, iid, old, "transfer", target=s.aid)
    assert response.status_code == 200, response.text
    items = (await s.tf_reviewer.get("/api/v1/my/todo")).json()
    assert all(item["node_id"] != old for item in items)
    assert (await s.tf_reviewer.post(f"/api/v1/my/todo/{old}/act", json={"action": "approve"})).status_code == 404
    await vote(s, iid, "主管", s.aid, "approve", "pending")
    current = (await pending(s, iid))["培训", s.tf_reviewer_id]
    assert (await admin_action(s, iid, current, "return")).json()["status"] == "pending"
    assert set(await pending(s, iid)) == {("主管", s.aid)}
    await vote(s, iid, "主管", s.aid, "approve", "pending")
    last = (await pending(s, iid))["培训", s.tf_reviewer_id]
    assert (await admin_action(s, iid, last, "reject")).json()["status"] == "rejected"
    assert [row["status"] for row in reservations(await flow_state(s), iid)] == ["released"]


@pytest.mark.asyncio
@pytest.mark.parametrize("canvas,scenario", [(False,"unassigned"), (True,"unassigned"),
                                            (True,"no_account"), (True,"multiple_accounts")])
async def test_missing_department_manager_preserves_training_seat_until_handled(training_flow_case, canvas, scenario):
    s = training_flow_case
    async with s.factory() as db:
        person = await db.get(Employee, s.people[0])
        dept = await db.get(Department, person.department_id)
        assert dept.leader_employee_id is None
        if scenario == "no_account":
            dept.leader_employee_id = s.people[2]
        if scenario == "multiple_accounts":
            dept.leader_employee_id = s.people[1]
            admin_user = await db.get(User, s.aid)
            old_employee = admin_user.employee_id
            admin_user.employee_id = s.people[1]
        await db.commit()
    try:
        iid = await apply(s, flow(step("初审", s.tf_reviewer_id), department(), canvas=canvas))
        await vote(s, iid, "初审", s.tf_reviewer_id, "approve", "pending")
        await check_held(s, iid)
        available = (await s.admin.get(BASE, params={"status":"pending", "unassigned_only":"true"})).json()
        assert iid in [row["id"] for row in available["items"]]
        tasks = await pending(s, iid)
        assert set(tasks) == {("部门", None)}
        # 普通审批人仍只能处理分给自己的待办。
        assert (await s.tf_reviewer.get(BASE)).status_code == 403
        returned = await admin_action(s, iid, tasks["部门", None], "return")
        assert returned.status_code == 200 and returned.json()["status"] == "pending", returned.text
        await vote(s, iid, "初审", s.tf_reviewer_id, "approve", "pending")
        next_id = (await pending(s, iid))["部门", None]
        assert next_id != tasks["部门", None]
        assert (await admin_action(s, iid, next_id, "approve")).json()["status"] == "approved"
        await assert_approved(s, iid, s.tf_plans[0])
    finally:
        async with s.factory() as db:
            dept = await db.get(Department, dept.id)
            dept.leader_employee_id = None
            if scenario == "multiple_accounts":
                admin_user = await db.get(User, s.aid)
                admin_user.employee_id = old_employee
            await db.commit()


@pytest.mark.asyncio
async def test_missing_department_manager_keeps_and_releases_leave_quota(completion):
    s = completion
    balance = await quota(s)
    version = await s.db.scalar(select(FlowTemplateVersion).join(FlowTemplate,
        FlowTemplate.id == FlowTemplateVersion.template_id).where(FlowTemplate.business_type == "leave"))
    version.definition = flow(department())
    await s.db.flush()
    submitted = await s.client.post("/api/v1/my/requests", json=s.body())
    assert submitted.status_code == 201, submitted.text
    assert submitted.json()["status"] == "pending"
    iid = submitted.json()["instance_id"]
    await s.db.refresh(balance)
    assert (balance.reserved_days, balance.used_days) == (1, 0)
    node = await s.db.scalar(select(FlowNodeInstance).where(FlowNodeInstance.instance_id == iid))
    assert node.assignee_id is None and node.status == "pending"
    rejected = await s.client.post(f"{BASE}/{iid}/tasks/{node.id}/act",
        json={"action":"reject", "reason":"核对后退回"})
    assert rejected.status_code == 200 and rejected.json()["status"] == "rejected", rejected.text
    await s.db.refresh(balance)
    assert (balance.reserved_days, balance.used_days) == (0, 0)


@pytest.mark.asyncio
async def test_manager_can_see_only_in_scope_and_cannot_act_on_hidden_salary(salary_case):
    s = salary_case
    created = await submit(s, {**await basis(s), "new_amount":"11543.21"})
    assert created.status_code == 201
    iid = created.json()["instance_id"]
    grant = await patch_role(s.admin, s.rid, {"permission_codes":[PERMISSION], "data_scope_type":"self",
                                              "field_visibility":{}})
    assert grant.status_code == 200, grant.text
    manager, response = await s.login()
    assert response.status_code == 200
    view = await manager.get(f"{BASE}/{iid}")
    assert view.status_code == 200 and "11543.21" not in view.text
    data = view.json()
    assert data["content_hidden"] and not data["pending_nodes"][0]["allowed_actions"]
    assert (await admin_action(s, iid, data["pending_nodes"][0]["id"], "approve", client=manager)).status_code == 403
    people = await manager.get(f"{BASE}/{iid}/assignees")
    assert people.status_code == 404


@pytest.mark.asyncio
async def test_required_extra_review_cannot_be_bypassed_by_another_yes_vote(training_flow_case):
    from app.services.field_visibility import legacy_policy
    s = training_flow_case
    # 为这次三人办理准备第三位可查看培训申请的普通角色。
    access = await patch_role(s.admin, s.rid, {"permission_codes":["portal:access"], "data_scope_type":"self",
        "field_visibility":legacy_policy(["portal:access"])})
    assert access.status_code == 200
    s.tf_worker, logged = await s.login()
    assert logged.status_code == 200
    iid = await apply(s, flow(step("任选一位", s.aid, s.tf_reviewer_id)))
    starting = (await pending(s,iid))["任选一位",s.tf_reviewer_id]
    arranged = await admin_action(s, iid, starting, "add_before", target=s.uid)
    assert arranged.status_code == 200, arranged.text
    await vote(s, iid, "任选一位", s.aid, "approve", "pending")
    await check_held(s, iid)
    await vote(s, iid, "任选一位", s.uid, "approve", "pending")
    await vote(s, iid, "任选一位", s.tf_reviewer_id, "reject", "rejected")
    assert [r["status"] for r in reservations(await flow_state(s),iid)] == ["released"]


@pytest.mark.asyncio
async def test_only_one_employees_requests_are_listed_for_a_self_scope_manager(training_flow_case):
    from tests.rbac_client import patch_user
    s = training_flow_case
    iid = await apply(s, flow(department()))
    role = await patch_role(s.admin, s.rid, {"permission_codes":[PERMISSION], "data_scope_type":"self",
        "field_visibility":{"flow:view_other_sensitive":{"approval":"visible"}}})
    assert role.status_code == 200
    owner, login = await s.login()
    assert login.status_code == 200
    result = await owner.get(BASE, params={"status":"pending", "unassigned_only":"true", "page_size":1})
    assert result.status_code == 200 and result.json()["total"] == 1
    assert result.json()["items"][0]["id"] == iid
    # 保留同一个角色，将合成管理员账号正常关联到另一员工，其本人范围随之改变。
    changed = await patch_user(s.admin, s.uid, {"employee_id":s.people[2]})
    assert changed.status_code == 200
    reader, reply = await s.login()
    assert reply.status_code == 200
    other = await reader.get(BASE, params={"unassigned_only":"true"})
    assert other.status_code == 200 and other.json()["total"] == 0
    assert (await reader.get(f"{BASE}/{iid}")).status_code == 404
    task = (await pending(s,iid))["部门",None]
    assert (await admin_action(s, iid, task, "approve", client=reader)).status_code == 404
    await check_held(s,iid)

@pytest.mark.asyncio
async def test_malformed_original_has_no_manager_actions_even_with_all_display_permissions(approval_state):
    s = approval_state
    iid, nid = await historical_request(s, "salary_adjust", "缺少原填写内容")
    before = await protected_workflow(s, iid)
    view = await s.a.get(f"{BASE}/{iid}")
    assert view.status_code == 200
    data = view.json()
    assert data["form"] == {} and not data["pending_nodes"][0]["allowed_actions"]
    for action in ("approve", "reject", "return"):
        res = await s.a.post(f"{BASE}/{iid}/tasks/{nid}/act", json={"action":action,"reason":"核对原单"})
        assert res.status_code == 404 and "核对原单" in res.text
    assert await protected_workflow(s, iid) == before


@pytest.mark.asyncio
@pytest.mark.parametrize("admin", [False, True])
@pytest.mark.parametrize("canvas", [False, True])
async def test_direct_rejection_restarts_leave_from_first_step_and_rechecks_quota(completion, admin, canvas):
    from app.models.attendance import LeaveRecord

    s = completion
    balance = await quota(s, amount=1)
    version = await s.db.scalar(select(FlowTemplateVersion).join(FlowTemplate,
        FlowTemplate.id == FlowTemplateVersion.template_id).where(FlowTemplate.business_type == "leave"))
    version.definition = flow(step("主管", s.actor), step("人事", s.actor), canvas=canvas)
    await s.db.flush()
    submitted = await s.client.post("/api/v1/my/requests", json=s.body())
    assert submitted.status_code == 201, submitted.text
    iid = submitted.json()["instance_id"]

    async def todo():
        rows = (await s.client.get("/api/v1/my/todo")).json()
        return next(row for row in rows if row["instance_id"] == iid)

    first = await todo()
    assert first["node_name"] == "主管" and first["can_reject_to_applicant"]
    approved = await s.client.post(f"/api/v1/my/todo/{first['node_id']}/act", json={"action":"approve"})
    assert approved.json()["status"] == "pending"
    second = await todo()
    assert second["node_name"] == "人事"
    url = (f"{BASE}/{iid}/tasks/{second['node_id']}/act" if admin
           else f"/api/v1/my/todo/{second['node_id']}/act")
    decision = {"action":"reject", "reason":"请核对假期"} if admin else {"action":"reject_to_applicant", "comment":"请核对假期"}
    for action in ("approve", decision["action"], "return" if admin else "reject"):
        changed = await s.client.post(url, json={**decision, "action":action, "field_updates":{"start_time":"10:00"}})
        assert changed.status_code == 422, changed.text
        assert (await todo())["node_id"] == second["node_id"]
    rejected = await s.client.post(url, json=decision)
    assert rejected.status_code == 200 and rejected.json()["status"] == "rejected", rejected.text
    assert not [r for r in (await s.client.get("/api/v1/my/todo")).json() if r["instance_id"] == iid]
    await s.db.refresh(balance)
    assert (balance.used_days, balance.reserved_days) == (0, 0)

    too_long = await s.client.post(f"/api/v1/my/requests/{iid}/resubmit", json={"detail":{"end_date":"2026-11-04"}})
    assert too_long.status_code == 409, too_long.text
    again = await s.client.post(f"/api/v1/my/requests/{iid}/resubmit",
        json={"detail":{"start_date":"2026-11-03", "end_date":"2026-11-03"}})
    assert again.status_code == 200 and again.json()["status"] == "pending", again.text
    current = await todo()
    assert current["node_name"] == "主管" and current["node_id"] != first["node_id"]
    await s.db.refresh(balance)
    assert (balance.used_days, balance.reserved_days) == (0, 1)
    for expected in ("主管", "人事"):
        current = await todo()
        assert current["node_name"] == expected
        approved = await s.client.post(f"/api/v1/my/todo/{current['node_id']}/act", json={"action":"approve"})
        assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    leave = await s.db.scalar(select(LeaveRecord).where(LeaveRecord.approval_instance_id == iid))
    assert str(leave.start_date) == str(leave.end_date) == "2026-11-03"
    old = await s.db.get(FlowNodeInstance, second["node_id"])
    assert old.status == "rejected"


@pytest.mark.asyncio
async def test_two_reviewers_append_independent_notes_and_only_current_step_can_read(training_flow_case):
    s = training_flow_case
    everyone = step("共同审批", s.tf_reviewer_id, s.aid, mode="all")
    everyone["field_access"] = {"note":{"mode":"editable", "required":True}}
    hidden = step("核对报名", s.aid)
    hidden["field_access"] = {}
    iid = await apply(s, flow(everyone, hidden))
    ids = await pending(s, iid)
    reviewer_url = f"/api/v1/my/todo/{ids['共同审批',s.tf_reviewer_id]}/act"
    assert (await s.tf_reviewer.post(reviewer_url, json={"action":"approve"})).status_code == 422
    first = await s.tf_reviewer.post(reviewer_url, json={"action":"approve","field_updates":{"note":"主管已核对"}})
    assert first.status_code == 200 and first.json()["status"] == "pending", first.text
    history = (await s.admin.get(f"{BASE}/{iid}")).json()
    assert history["form"] == {}
    task, = history["pending_nodes"]
    assert task["form"]["note"] == "参加已开放的培训"
    assert [line["note"] for line in task["step_notes"]] == ["主管已核对"]
    second = await s.admin.post(f"{BASE}/{iid}/tasks/{task['id']}/act",
        json={"action":"approve", "reason":"核对结果", "field_updates":{"note":"人事已核对"}})
    assert second.status_code == 200 and second.json()["status"] == "pending", second.text
    entry = (await s.admin.get(f"{BASE}/{iid}")).json()
    assert entry["pending_nodes"][0]["form"] == {} and not entry["pending_nodes"][0]["step_notes"]
    assert "主管已核对" not in str(entry) and "人事已核对" not in str(entry)
    nid = (await pending(s, iid))["核对报名",s.aid]
    refused = await s.admin.post(f"/api/v1/my/todo/{nid}/act", json={"action":"reject_to_applicant","comment":"请补资料"})
    assert refused.status_code == 200 and refused.json()["status"] == "rejected", refused.text
    again = await s.tf_worker.post(f"/api/v1/my/requests/{iid}/resubmit", json={"detail":{"note":"员工补充报名原因"}})
    assert again.status_code == 200 and again.json()["status"] == "pending", again.text
    active = (await s.admin.get(f"{BASE}/{iid}")).json()["pending_nodes"]
    assert len(active) == 2 and all(task["form"]["note"] == "员工补充报名原因" and not task["step_notes"] for task in active)
    async with s.factory() as db:
        from app.models.approval import FlowActionLog
        rows = list(await db.scalars(select(FlowActionLog).where(
            FlowActionLog.instance_id==iid, FlowActionLog.action=="step_note").order_by(FlowActionLog.id)))
        assert [(r.actor_id,r.form_snapshot["note"]) for r in rows] == [(s.tf_reviewer_id,"主管已核对"),(s.aid,"人事已核对")]


@pytest.mark.asyncio
async def test_locked_leave_after_resubmission_rolls_back_final_vote_and_note(completion):
    from datetime import date
    from app.models.attendance import LeaveRecord
    from app.models.attendance_lock import AttendanceLock, AttendanceLockEvent
    from app.models.approval import FlowActionLog

    s = completion
    balance = await quota(s)
    employee_id = s.people[0].id
    review = step("请假审批", s.actor)
    review["field_access"] = {"note":{"mode":"editable", "required":False}}
    submitted, _ = await s.create(nodes=[review, {"id":"end","type":"end"}])
    assert submitted.status_code == 201, submitted.text
    iid = submitted.json()["instance_id"]
    async def current():
        return next(r for r in (await s.client.get("/api/v1/my/todo")).json() if r["instance_id"] == iid)
    first = await current()
    ret = await s.client.post(f"/api/v1/my/todo/{first['node_id']}/act",
        json={"action":"reject_to_applicant", "comment":"请调整时间"})
    assert ret.status_code == 200 and ret.json()["status"] == "rejected"
    day = date(2026,11,3)
    period = AttendanceLock(name="请假更正核对", start_date=day, end_date=day,
        employee_ids=[employee_id], created_by=s.actor, reason="已核对")
    s.db.add(period)
    await s.db.flush()
    period_id = period.id
    s.db.add(AttendanceLockEvent(lock_id=period_id, action="locked", actor_id=s.actor, reason="已核对"))
    await s.db.commit()
    res = await s.client.post(f"/api/v1/my/requests/{iid}/resubmit",
        json={"detail":{"start_date":day.isoformat(), "end_date":day.isoformat()}})
    assert res.status_code == 200 and res.json()["status"] == "pending", res.text
    task = await current()
    path = f"{BASE}/{iid}/tasks/{task['node_id']}/act"
    body = {"action":"approve","reason":"核对时段", "field_updates":{"note":"审批人补充说明"}}
    denied = await s.client.post(path, json=body)
    assert denied.status_code == 409 and "锁定" in denied.text, denied.text
    assert (await current())["node_id"] == task["node_id"]
    assert await s.db.scalar(select(FlowActionLog.id).where(FlowActionLog.instance_id==iid,
        FlowActionLog.action=="step_note")) is None
    assert await s.db.scalar(select(LeaveRecord.id).where(LeaveRecord.approval_instance_id==iid)) is None
    await s.db.refresh(balance)
    assert (balance.used_days,balance.reserved_days) == (0,1)
    s.db.add(AttendanceLockEvent(lock_id=period_id, action="unlocked", actor_id=s.actor, reason="核对后重新办理"))
    await s.db.commit()
    accepted = await s.client.post(path, json=body)
    assert accepted.status_code == 200 and accepted.json()["status"] == "approved", accepted.text
    await s.db.refresh(balance)
    assert (balance.used_days,balance.reserved_days) == (1,0)

@pytest.mark.asyncio
async def test_old_salary_request_keeps_original_actions_without_unavailable_resubmission(approval_state):
    from app.services.field_visibility import legacy_policy
    from tests.test_insurance_piecework_visibility import role_login

    s = approval_state
    iid, nid = await historical_request(s, 'salary_adjust', {'note':'旧申请'})
    codes = ['portal:access']
    client = await role_login(s, codes, legacy_policy(codes))
    row = next(r for r in (await client.get('/api/v1/my/todo')).json() if r['instance_id'] == iid)
    assert row['can_act'] and not row['can_reject_to_applicant']
    before = await protected_workflow(s, iid)
    denied = await client.post(f'/api/v1/my/todo/{nid}/act',
        json={'action':'reject_to_applicant','comment':'核对原单'})
    assert denied.status_code == 404 and '不支持' in denied.text
    assert await protected_workflow(s, iid) == before
