"""员工提交、审批人办理、重审及批准后业务结果的服务器检查。"""
import pytest
from sqlalchemy import select

from app.models.approval import FlowNodeInstance, FlowTemplate, FlowTemplateVersion
from tests.test_approval_completion import act as act_leave, completion
from tests.test_hs01_scope import sample
from tests.test_hs02_sessions import accounts
from tests.test_leave_usage import quota
from tests.test_payroll_transactions import payroll_transactions
from tests.test_request_contract import requests_sample
from tests.test_training_approval_flow import assert_approved, body, create, reservations
from tests.test_training_write_access import training_writer
from tests.training_approval_fixtures import flow_state, publish_definition, training_flow_case


def step(key, *people, mode="any", minimum=1, reject="to_previous"):
    return {"id": key, "name": key, "type": "approval", "need_all_or": mode,
            "min_approvals": minimum, "reject_strategy": reject,
            "approver_rule": {"type": "specified_user", "user_ids": list(people)}}


def flow(*steps, canvas=True):
    config = {"auto_pass_same_person": False, "auto_pass_approved": False}
    if canvas:
        config["routing_version"] = 2
    return {"config": config, "nodes": [*steps, {"id": "end", "type": "end", "name": "结束"}]}


async def pending(s, iid):
    async with s.factory() as db:
        rows = await db.scalars(select(FlowNodeInstance).where(
            FlowNodeInstance.instance_id == iid, FlowNodeInstance.status == "pending"))
        return {(r.node_key, r.assignee_id): r.id for r in rows}


async def vote(s, iid, key, actor, action, status):
    nid = (await pending(s, iid))[key, actor]
    client = {s.tf_reviewer_id: s.tf_reviewer, s.aid: s.admin, s.uid: s.tf_worker}[actor]
    result = await client.post(f"/api/v1/my/todo/{nid}/act", json={"action": action})
    assert result.status_code == 200, result.text
    assert result.json()["status"] == status
    return nid


async def apply(s, definition, plan=None):
    await publish_definition(s, definition)
    created, _ = await create(s, request=body(s, plan))
    return created.json()["instance_id"]


async def check_held(s, iid):
    assert [r["status"] for r in reservations(await flow_state(s), iid)] == ["held"]


@pytest.mark.asyncio
async def test_new_or_vote_waits_but_inflight_old_template_keeps_veto(training_flow_case):
    s = training_flow_case
    group = step("小组审批", s.tf_reviewer_id, s.aid)
    old = await apply(s, flow(group, canvas=False))
    new = await apply(s, flow(group), plan=s.tf_plans[1])
    await vote(s, old, "小组审批", s.tf_reviewer_id, "reject", "rejected")
    assert [r["status"] for r in reservations(await flow_state(s), old)] == ["released"]
    await vote(s, new, "小组审批", s.tf_reviewer_id, "reject", "pending")
    await check_held(s, new)
    await vote(s, new, "小组审批", s.aid, "approve", "approved")
    await assert_approved(s, new, s.tf_plans[1])


@pytest.mark.asyncio
@pytest.mark.parametrize("mode,minimum", [("all", 1), ("count", 2)])
async def test_impossible_vote_returns_to_applicant_and_releases_one_seat(training_flow_case, mode, minimum):
    s = training_flow_case
    reviewers = [s.tf_reviewer_id, s.aid, s.uid]
    iid = await apply(s, flow(step("培训审批", *reviewers, mode=mode, minimum=minimum)))
    if mode == "count":
        await vote(s, iid, "培训审批", s.tf_reviewer_id, "reject", "pending")
        await check_held(s, iid)
    await vote(s, iid, "培训审批", s.aid, "reject", "rejected")
    assert not await pending(s, iid)
    assert [r["status"] for r in reservations(await flow_state(s), iid)] == ["released"]


@pytest.mark.asyncio
async def test_nested_rework_reuses_actual_reviewers_and_returns_to_rejecting_step(training_flow_case):
    s = training_flow_case
    a, b = s.tf_reviewer_id, s.aid
    iid = await apply(s, flow(step("主管", a), step("部门复核", a, b, mode="all"), step("培训负责人", b)))
    first = await vote(s, iid, "主管", a, "approve", "pending")
    await vote(s, iid, "部门复核", a, "approve", "pending")
    await vote(s, iid, "部门复核", b, "approve", "pending")
    await vote(s, iid, "培训负责人", b, "reject", "pending")
    assert set(await pending(s, iid)) == {("部门复核", a), ("部门复核", b)}
    await check_held(s, iid)
    # 在重审的一步再次退回，随后两轮都必须有新的决定。
    rejecting_task = await vote(s, iid, "部门复核", b, "reject", "pending")
    tasks = await pending(s, iid)
    assert set(tasks) == {("主管", a)} and tasks["主管", a] != first
    replay = await s.tf_reviewer.post(f"/api/v1/my/todo/{first}/act", json={"action": "approve"})
    assert replay.status_code == 404
    await vote(s, iid, "主管", a, "approve", "pending")
    await vote(s, iid, "部门复核", b, "approve", "pending")
    await vote(s, iid, "部门复核", a, "approve", "pending")
    assert set(await pending(s, iid)) == {("培训负责人", b)}
    await check_held(s, iid)
    await vote(s, iid, "培训负责人", b, "approve", "approved")
    records = await assert_approved(s, iid, s.tf_plans[0])
    actions = [r["action"] for r in records["flow_action_log"].values() if r["instance_id"] == iid]
    assert actions.count("return_previous") == actions.count("review_again") == 2
    returned = [r for r in records["flow_action_log"].values() if r["action"] == "return_previous"]
    assert any(r["node_instance_id"] == rejecting_task and r["actor_id"] == b for r in returned)


@pytest.mark.asyncio
async def test_explicit_return_releases_then_restarts_with_supervisor(training_flow_case):
    s = training_flow_case
    a, b = s.tf_reviewer_id, s.aid
    iid = await apply(s, flow(step("主管", a), step("培训负责人", b, reject="to_applicant")))
    await vote(s, iid, "主管", a, "approve", "pending")
    await vote(s, iid, "培训负责人", b, "reject", "rejected")
    assert not await pending(s, iid)
    response = await s.tf_worker.post(f"/api/v1/my/requests/{iid}/resubmit", json={"detail": {"note": "补充培训说明"}})
    assert response.status_code == 200, response.text
    assert set(await pending(s, iid)) == {("主管", a)}
    await vote(s, iid, "主管", a, "approve", "pending")
    await vote(s, iid, "培训负责人", b, "approve", "approved")
    await assert_approved(s, iid, s.tf_plans[0])


def parallel():
    return {"id": "条件", "name": "报名条件", "type": "condition", "branches": {
        "parallel": True, "cases": [
            {"expr": "training_plan_id > 0", "targets": ["甲"]},
            {"expr": "training_plan_id > 0", "targets": ["乙"]},
        ], "else": ["备用"]}}


@pytest.mark.asyncio
async def test_join_return_reopens_both_actual_branches_before_restarting_join(training_flow_case):
    s = training_flow_case
    a, b = s.tf_reviewer_id, s.aid
    iid = await apply(s, flow(parallel(), step("甲", a), step("乙", a), step("备用", b), step("汇合", b)))
    await vote(s, iid, "甲", a, "approve", "pending")
    await vote(s, iid, "乙", a, "approve", "pending")
    await vote(s, iid, "汇合", b, "reject", "pending")
    assert set(await pending(s, iid)) == {("甲", a), ("乙", a)}
    await vote(s, iid, "乙", a, "approve", "pending")
    assert set(await pending(s, iid)) == {("甲", a)}
    await vote(s, iid, "甲", a, "approve", "pending")
    await vote(s, iid, "汇合", b, "approve", "approved")
    await assert_approved(s, iid, s.tf_plans[0])


@pytest.mark.asyncio
async def test_parallel_branches_can_return_to_same_supervisor(training_flow_case):
    s = training_flow_case
    a, b = s.tf_reviewer_id, s.aid
    iid = await apply(s, flow(step("主管", a), parallel(), step("甲", b), step("乙", b), step("备用", b)))
    await vote(s, iid, "主管", a, "approve", "pending")
    await vote(s, iid, "甲", b, "reject", "pending")
    await vote(s, iid, "乙", b, "reject", "pending")
    assert set(await pending(s, iid)) == {("主管", a)}
    await vote(s, iid, "主管", a, "approve", "pending")
    assert set(await pending(s, iid)) == {("甲", b), ("乙", b)}
    await vote(s, iid, "乙", b, "approve", "pending")
    await vote(s, iid, "甲", b, "approve", "approved")
    await assert_approved(s, iid, s.tf_plans[0])


@pytest.mark.asyncio
async def test_leave_reservation_stays_held_until_re_review_finishes(completion):
    s = completion
    balance = await quota(s)
    version = await s.db.scalar(select(FlowTemplateVersion).join(FlowTemplate,
        FlowTemplate.id == FlowTemplateVersion.template_id).where(FlowTemplate.business_type == "leave"))
    version.definition = flow(step("请假初审", s.actor), step("请假复审", s.actor))
    await s.db.flush()
    create_response = await s.client.post("/api/v1/my/requests", json=s.body())
    assert create_response.status_code == 201, create_response.text
    iid = create_response.json()["instance_id"]
    for action in ["approve", "reject", "approve", "approve"]:
        result = await act_leave(s, iid, action)
        assert result.status_code == 200, result.text
        await s.db.refresh(balance)
        if result.json()["status"] == "pending":
            assert (balance.reserved_days, balance.used_days) == (1, 0)
    assert result.json()["status"] == "approved"
    assert (balance.reserved_days, balance.used_days) == (0, 1)
