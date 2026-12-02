"""同一份草稿的保存、检查、发布，以及对原有申请的保护。"""
import pytest

from tests.test_flow_management_waiting_access import accounts, flow_writer, flow_state, definition


@pytest.mark.asyncio
async def test_saved_draft_requires_same_revision_and_keeps_running_version(flow_writer):
    staff = flow_writer
    template_id, original_id = staff.flow_templates[1], staff.flow_versions[1]
    path = f"/api/v1/flow/templates/{template_id}"
    before = await flow_state(staff)
    original = (await staff.worker.get(path)).json()
    assert original["current_version_id"] == original_id
    updated = definition(staff.uid, revised=True)
    save = await staff.worker.put(path, json={"definition": updated, "expected_draft_token": original["draft_token"]})
    assert save.status_code == 200, save.text

    draft = (await staff.worker.get(path)).json()
    draft_id = draft["versions"][0]["id"]
    assert draft["current_version_id"] == original_id != draft_id
    assert not draft["versions"][0]["published"] and draft["definition"] == updated
    checked = await staff.worker.post(path + "/validate")
    assert checked.status_code == 200 and checked.json()["ok"]
    assert checked.json()["draft_token"] == draft["draft_token"] != original["draft_token"]

    change = await staff.worker.put(path, json={"name": "重新核对的流程", "expected_draft_token": draft["draft_token"]})
    assert change.status_code == 200
    state = await flow_state(staff)
    for op, route, payload in [
        ("PUT", path, {"name": "旧页面中的名称"}),
        ("POST", path + "/publish", {}),
    ]:
        stale = await staff.worker.request(op, route, json={**payload, "expected_draft_token": checked.json()["draft_token"]})
        assert stale.status_code == 409 and "重新打开" in stale.text
        assert await flow_state(staff) == state

    token = (await staff.worker.post(path + "/validate")).json()["draft_token"]
    published = await staff.worker.post(path + "/publish", json={"expected_draft_token": token})
    assert published.status_code == 200, published.text
    assert (await staff.worker.get(path)).json()["current_version_id"] == draft_id
    after = await flow_state(staff)
    assert after["flow_instance"] == before["flow_instance"]
    assert after["flow_template_version"][original_id] == before["flow_template_version"][original_id]
    for key, node in before["flow_node_def"].items():
        assert after["flow_node_def"][key] == node
