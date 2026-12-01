"""有历史的模板必须明确拒删；与普通草稿的等待收权检查分开。"""
import json
from copy import deepcopy
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.models.approval import FlowActionLog, FlowInstance, FlowNodeInstance, FlowTemplate, FlowTemplateVersion
from tests.test_hs02_sessions import accounts
from tests.test_flow_management_waiting_access import flow_writer, flow_state


@pytest.mark.asyncio
@pytest.mark.parametrize('history', ['completed_instance', 'disabled_published'])
async def test_authorized_template_delete_preserves_published_or_completed_history(flow_writer, history):
    s = flow_writer
    moment = datetime(2026, 1, 10, 9, 0, tzinfo=timezone.utc)
    async with s.factory() as db:
        template = await db.get(FlowTemplate, s.flow_templates[0])
        version = await db.get(FlowTemplateVersion, s.flow_versions[0])
        template.status = 'disabled'
        version.published = True
        version.published_by = s.aid
        version.published_at = moment
        if history == 'completed_instance':
            instance = FlowInstance(business_type=template.business_type, business_id='FH-' + uuid4().hex[:20],
                template_version_id=version.id, applicant_id=s.aid, status='approved', current_node_key=None,
                form_snapshot={'title': '保留已结束合成审批', 'applicant_employee_id': s.flow_people[1],
                    'note': '原审批依据保持'}, idempotency_key=str(uuid4()), action_count=1, finished_at=moment)
            db.add(instance)
            await db.flush()
            node = FlowNodeInstance(instance_id=instance.id, node_key='review', node_type='approval',
                name='原已完成待办', assignee_id=s.uid, status='approved', approved_count=1,
                dedup_key='FH-' + uuid4().hex)
            db.add(node)
            await db.flush()
            db.add(FlowActionLog(instance_id=instance.id, node_instance_id=node.id, node_key='review',
                action='approve', actor_id=s.uid, comment='原审批意见保持',
                form_snapshot=deepcopy(instance.form_snapshot), template_version_id=version.id, created_at=moment))
            # 原20项文件和夹具不改；本用例额外历史也纳入同一个逐字段快照和独立清理范围。
            s.flow_instances.append(instance.id)
        await db.commit()
    before = await flow_state(s)
    response = await s.worker.delete(f'/api/v1/flow/templates/{s.flow_templates[0]}')
    after = await flow_state(s)
    expected_text = '审批记录' if history == 'completed_instance' else '曾发布'
    readable = response.status_code == 404 and expected_text in response.json().get('message', '')
    print(json.dumps(dict(proof='FLOW_TEMPLATE_HISTORY_PRESERVED', history=history,
        status=response.status_code, readable_refusal=readable, original_records_unchanged=after == before)))
    assert readable
    assert after == before
    reread = await s.worker.get(f'/api/v1/flow/templates/{s.flow_templates[0]}')
    assert reread.status_code == 200 and reread.json()['status'] == 'disabled'
    assert any(row['id'] == s.flow_versions[0] and row['published'] for row in reread.json()['versions'])
