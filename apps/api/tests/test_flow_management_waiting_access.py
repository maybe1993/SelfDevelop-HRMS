"""审批模板维护及管理端终止：真实账号、真实等待，未运行的独立服务器反例。"""
import asyncio
import json
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text

from app.models.approval import (
    BUSINESS_TYPES, ApprovalBusinessEffect, FlowActionLog, FlowCC, FlowInstance,
    FlowNodeDef, FlowNodeInstance, FlowTemplate, FlowTemplateVersion,
)
from app.models.attendance import LeaveQuota, LeaveUsage
from app.models.system import Department, Employee, User
from tests.test_hs02_sessions import accounts
from tests.test_training_write_access import wait_for_holder
from tests.rbac_client import patch_role


VISIBLE = {'flow:view_other_sensitive': {'approval': 'visible'}}


def definition(uid, revised=False):
    return {'nodes': [
        {'id': 'review', 'name': '新核对节点' if revised else '原核对节点', 'type': 'approval',
            'approver_rule': {'type': 'specified_user', 'user_ids': [uid]}},
        {'id': 'end', 'name': '结束', 'type': 'end'},
    ], 'config': {'auto_pass_same_person': False}}


@pytest_asyncio.fixture
async def flow_writer(accounts):
    s = accounts
    s.admin, response = await s.login(is_admin=True)
    assert response.status_code == 200
    prefix = 'FW-' + uuid4().hex[:12]
    async with s.factory() as db:
        used = set((await db.scalars(select(FlowTemplate.business_type))).all())
        choices = [kind for kind in BUSINESS_TYPES if kind not in used and kind not in ('leave', 'salary_adjust', 'si_change')]
        assert 'leave' not in used and len(choices) >= 3, '隔离库没有足够空闲业务类型，不得覆盖原模板'
        s.flow_kinds = [choices[0], choices[1], 'leave', choices[2]]
        departments = [Department(code=prefix + str(i), name='审批合成部门' + str(i), status='active', level=1)
            for i in range(2)]
        db.add_all(departments)
        await db.flush()
        people = [Employee(employee_no=prefix + str(i), name='审批合成员工' + str(i),
            department_id=departments[i].id, status='active', hire_date=datetime(2026, 1, 1, tzinfo=timezone.utc))
            for i in range(2)]
        templates = [FlowTemplate(business_type=kind, name='审批合成模板' + str(i),
            status='draft' if i == 0 else 'published') for i, kind in enumerate(s.flow_kinds[:3])]
        db.add_all([*people, *templates])
        await db.flush()
        versions = [FlowTemplateVersion(template_id=tpl.id, version=1,
            definition=definition(s.uid), variables=[], published=i != 0,
            published_by=s.aid if i != 0 else None,
            published_at=datetime(2026, 1, 1, tzinfo=timezone.utc) if i != 0 else None)
            for i, tpl in enumerate(templates)]
        db.add_all(versions)
        await db.flush()
        defs = []
        for tpl, version in zip(templates, versions):
            tpl.current_version_id = version.id
            for index, node in enumerate(definition(s.uid)['nodes']):
                defs.append(FlowNodeDef(version_id=version.id, node_key=node['id'], node_type=node['type'],
                    name=node['name'], sort_no=index, config={k: v for k, v in node.items()
                        if k not in ('id', 'type', 'name')}))
        instances = [FlowInstance(business_type=tpl.business_type, business_id=prefix + str(i),
            template_version_id=version.id, applicant_id=s.aid, status='pending', current_node_key='review',
            form_snapshot={'title': '合成审批原申请', 'applicant_employee_id': people[1].id,
                'applicant_name': people[1].name, 'note': '保留原申请内容'}, idempotency_key=prefix + str(i))
            for i, (tpl, version) in enumerate(zip(templates[1:], versions[1:]))]
        db.add_all([*defs, *instances])
        await db.flush()
        nodes = [FlowNodeInstance(instance_id=inst.id, node_key='review', node_type='approval',
            name='原待办', assignee_id=s.uid, status='pending', dedup_key=prefix + '-node-' + str(i))
            for i, inst in enumerate(instances)]
        quota = LeaveQuota(employee_id=people[1].id, leave_type='annual', year=2026,
            granted_days=Decimal('5'), used_days=Decimal('1'), reserved_days=Decimal('1'))
        usage = LeaveUsage(instance_id=instances[1].id, employee_id=people[1].id, leave_type='annual',
            state='reserved', calculation={'managed': {'2026': '1'}, 'original_marker': prefix})
        db.add_all([*nodes, quota, usage])
        for uid, employee in [(s.uid, people[0]), (s.aid, people[1])]:
            user = await db.get(User, uid)
            user.employee_id = employee.id
        await db.commit()
        s.flow_templates = [tpl.id for tpl in templates]
        s.flow_versions = [v.id for v in versions]
        s.flow_definition = defs[0].id
        s.flow_instances = [inst.id for inst in instances]
        s.flow_nodes = [node.id for node in nodes]
        s.flow_quota = quota.id
        s.flow_usage = usage.id
        s.flow_people = [person.id for person in people]
        s.flow_departments = [dept.id for dept in departments]
    try:
        roles = await s.admin.get('/api/v1/rbac/roles')
        assert roles.status_code == 200
        previous = next(row['field_visibility'] for row in roles.json() if row['id'] == s.rid)
        response = await patch_role(s.admin, s.rid, dict(permission_codes=['flow:read', 'flow:write'],
            data_scope_type='company', field_visibility=VISIBLE, expected_field_visibility=previous))
        assert response.status_code == 200
        s.worker, response = await s.login()
        assert response.status_code == 200
        yield s
    finally:
        async with s.factory() as db:
            await db.execute(delete(LeaveUsage).where(LeaveUsage.instance_id.in_(s.flow_instances)))
            await db.execute(delete(LeaveQuota).where(LeaveQuota.id == s.flow_quota))
            for model in [FlowActionLog, FlowCC, ApprovalBusinessEffect, FlowNodeInstance]:
                await db.execute(delete(model).where(model.instance_id.in_(s.flow_instances)))
            await db.execute(delete(FlowInstance).where(FlowInstance.id.in_(s.flow_instances)))
            templates = (await db.scalars(select(FlowTemplate).where(FlowTemplate.business_type.in_(s.flow_kinds)))).all()
            for tpl in templates:
                tpl.current_version_id = None
            await db.flush()
            tids = [tpl.id for tpl in templates]
            await db.execute(delete(FlowTemplateVersion).where(FlowTemplateVersion.template_id.in_(tids)))
            await db.execute(delete(FlowTemplate).where(FlowTemplate.id.in_(tids)))
            for uid in [s.uid, s.aid]:
                user = await db.get(User, uid)
                user.employee_id = None
            await db.flush()
            await db.execute(delete(Employee).where(Employee.id.in_(s.flow_people)))
            await db.execute(delete(Department).where(Department.id.in_(s.flow_departments)))
            await db.commit()


async def flow_state(s):
    templates = select(FlowTemplate.id).where(FlowTemplate.business_type.in_(s.flow_kinds))
    versions = select(FlowTemplateVersion.id).where(FlowTemplateVersion.template_id.in_(templates))
    criteria = [
        (FlowTemplate, FlowTemplate.id.in_(templates)),
        (FlowTemplateVersion, FlowTemplateVersion.template_id.in_(templates)),
        (FlowNodeDef, FlowNodeDef.version_id.in_(versions)),
        (FlowInstance, FlowInstance.id.in_(s.flow_instances)),
        (FlowNodeInstance, FlowNodeInstance.instance_id.in_(s.flow_instances)),
        (FlowActionLog, FlowActionLog.instance_id.in_(s.flow_instances)),
        (FlowCC, FlowCC.instance_id.in_(s.flow_instances)),
        (ApprovalBusinessEffect, ApprovalBusinessEffect.instance_id.in_(s.flow_instances)),
        (LeaveUsage, LeaveUsage.id == s.flow_usage),
        (LeaveQuota, LeaveQuota.id == s.flow_quota),
        (Employee, Employee.id.in_(s.flow_people)),
    ]
    result = {}
    async with s.factory() as db:
        for model, condition in criteria:
            rows = (await db.scalars(select(model).where(condition))).all()
            key_name = next(iter(model.__table__.primary_key.columns)).name
            result[model.__tablename__] = {getattr(row, key_name): {
                column.name: deepcopy(getattr(row, column.name)) for column in model.__table__.columns
            } for row in rows}
    return result


OPERATIONS = ['template_create', 'template_name', 'template_draft_definition', 'template_new_version',
    'template_publish', 'template_delete', 'terminate_instance', 'terminate_node', 'terminate_quota']
CASES = [(operation, change) for operation in OPERATIONS for change in ['none', 'permission']]
CASES += [('terminate_instance', 'scope'), ('terminate_instance', 'contents')]


async def prepare_operation(s, operation):
    if operation == 'template_new_version':
        async with s.factory() as db:
            tpl = await db.get(FlowTemplate, s.flow_templates[0])
            ver = await db.get(FlowTemplateVersion, s.flow_versions[0])
            tpl.status = 'published'
            ver.published = True
            ver.published_by = s.aid
            ver.published_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
            await db.commit()
    tid = s.flow_templates[0]
    root = '/api/v1/flow'
    specs = {
        'template_create': (FlowTemplate, None, 'POST', root + '/templates',
            {'business_type': s.flow_kinds[3], 'name': '正常新建审批合成模板', 'definition': definition(s.uid)}, 201),
        'template_name': (FlowTemplate, tid, 'PUT', f'{root}/templates/{tid}', {'name': '正常改名审批合成模板'}, 200),
        'template_draft_definition': (FlowNodeDef, s.flow_definition, 'PUT', f'{root}/templates/{tid}',
            {'definition': definition(s.uid, True)}, 200),
        'template_new_version': (FlowTemplate, tid, 'PUT', f'{root}/templates/{tid}',
            {'definition': definition(s.uid, True)}, 200),
        'template_publish': (FlowTemplateVersion, s.flow_versions[0], 'POST', f'{root}/templates/{tid}/publish', {}, 200),
        'template_delete': (FlowTemplateVersion, s.flow_versions[0], 'DELETE', f'{root}/templates/{tid}', {}, 200),
        'terminate_instance': (FlowInstance, s.flow_instances[0], 'POST',
            f'{root}/instances/{s.flow_instances[0]}/terminate', {'reason': '合成权限核对终止'}, 200),
        'terminate_node': (FlowNodeInstance, s.flow_nodes[0], 'POST',
            f'{root}/instances/{s.flow_instances[0]}/terminate', {'reason': '合成权限核对终止'}, 200),
        'terminate_quota': (LeaveQuota, s.flow_quota, 'POST',
            f'{root}/instances/{s.flow_instances[1]}/terminate', {'reason': '合成权限核对终止'}, 200),
    }
    return specs[operation]


def expect_node_defs(s, state, version_id, content):
    nodes = [row for row in state['flow_node_def'].values() if row['version_id'] == version_id]
    assert len(nodes) == len(content['nodes'])
    expected = [(node['id'], node['type'], node['name'], i,
        {k: v for k, v in node.items() if k not in ('id', 'type', 'name')}) for i, node in enumerate(content['nodes'])]
    assert [(node['node_key'], node['node_type'], node['name'], node['sort_no'], node['config'])
        for node in sorted(nodes, key=lambda row: row['sort_no'])] == expected


def assert_normal_effect(s, operation, payload, response, before, after):
    expected = deepcopy(before)
    tid, vid = s.flow_templates[0], s.flow_versions[0]
    if operation == 'template_name':
        expected['flow_template'][tid]['name'] = payload['name']
        expected['flow_template'][tid]['updated_at'] = after['flow_template'][tid]['updated_at']
    elif operation == 'template_draft_definition':
        expected['flow_template_version'][vid]['definition'] = payload['definition']
        expected['flow_template_version'][vid]['updated_at'] = after['flow_template_version'][vid]['updated_at']
        expected['flow_node_def'] = {key: row for key, row in expected['flow_node_def'].items() if row['version_id'] != vid}
        expected['flow_node_def'].update({key: row for key, row in after['flow_node_def'].items() if row['version_id'] == vid})
        expect_node_defs(s, after, vid, payload['definition'])
    elif operation in ['template_create', 'template_new_version']:
        added = set(after['flow_template_version']) - set(before['flow_template_version'])
        assert len(added) == 1
        new_vid = next(iter(added))
        new_ver = after['flow_template_version'][new_vid]
        if operation == 'template_create':
            new_tid = response.json()['id']
            assert set(after['flow_template']) - set(before['flow_template']) == {new_tid}
            new_tpl = after['flow_template'][new_tid]
            assert (new_tpl['business_type'], new_tpl['name'], new_tpl['status'], new_tpl['current_version_id']) == (
                s.flow_kinds[3], payload['name'], 'draft', new_vid)
            assert response.json()['version_id'] == new_vid
            expected['flow_template'][new_tid] = new_tpl
        else:
            new_tid = tid
            assert expected['flow_template'][tid]['current_version_id'] == vid  # 已发布流程仍使用原版本
            expected['flow_template'][tid]['updated_at'] = after['flow_template'][tid]['updated_at']
        assert (new_ver['template_id'], new_ver['version'], new_ver['definition'], new_ver['variables'],
            new_ver['published'], new_ver['published_by'], new_ver['published_at']) == (
            new_tid, 1 if operation == 'template_create' else 2, payload['definition'], [], False, None, None)
        expected['flow_template_version'][new_vid] = new_ver
        expect_node_defs(s, after, new_vid, payload['definition'])
        expected['flow_node_def'].update({key: row for key, row in after['flow_node_def'].items() if row['version_id'] == new_vid})
    elif operation == 'template_publish':
        published_at = after['flow_template_version'][vid]['published_at']
        assert published_at is not None
        expected['flow_template_version'][vid].update(published=True, published_by=s.uid,
            published_at=published_at, updated_at=after['flow_template_version'][vid]['updated_at'])
        expected['flow_template'][tid].update(status='published', updated_at=after['flow_template'][tid]['updated_at'])
    elif operation == 'template_delete':
        del expected['flow_template'][tid]
        del expected['flow_template_version'][vid]
        expected['flow_node_def'] = {key: row for key, row in expected['flow_node_def'].items() if row['version_id'] != vid}
    else:
        quota = operation == 'terminate_quota'
        iid, nid = s.flow_instances[1 if quota else 0], s.flow_nodes[1 if quota else 0]
        finished = after['flow_instance'][iid]['finished_at']
        assert finished is not None
        expected['flow_instance'][iid].update(status='terminated', finished_at=finished,
            updated_at=after['flow_instance'][iid]['updated_at'])
        expected['flow_node_instance'][nid].update(status='cancelled', updated_at=after['flow_node_instance'][nid]['updated_at'])
        added = set(after['flow_action_log']) - set(before['flow_action_log'])
        assert len(added) == 1
        log_id = next(iter(added))
        log = after['flow_action_log'][log_id]
        assert (log['instance_id'], log['action'], log['actor_id'], log['comment'], log['node_instance_id'],
            log['node_key'], log['form_snapshot'], log['created_at']) == (
            iid, 'terminate', s.uid, payload['reason'], None, None, {}, finished)
        expected['flow_action_log'][log_id] = log
        if quota:
            expected['leave_quota'][s.flow_quota].update(reserved_days=Decimal('0'),
                updated_at=after['leave_quota'][s.flow_quota]['updated_at'])
            expected['leave_usage'][s.flow_usage].update(state='released',
                updated_at=after['leave_usage'][s.flow_usage]['updated_at'])
    assert after == expected


@pytest.mark.asyncio
@pytest.mark.parametrize('operation,change', CASES)
async def test_flow_management_writes_recheck_after_actual_wait(flow_writer, operation, change):
    s = flow_writer
    model, key, method, path, payload, normal_status = await prepare_operation(s, operation)
    before = await flow_state(s)
    holder = s.factory()
    pending = None
    try:
        await holder.begin()
        if operation == 'template_create':
            holder.add(FlowTemplate(business_type=s.flow_kinds[3], name='另一事务未提交的占用模板', status='draft'))
            await holder.flush()
        else:
            await holder.execute(select(model).where(model.id == key).with_for_update())
        pid = await holder.scalar(text('SELECT pg_backend_pid()'))
        pending = asyncio.create_task(s.worker.request(method, path, json=payload))
        try:
            await wait_for_holder(s, pid, pending)
            if change == 'permission':
                revoked = await patch_role(s.admin, s.rid, {'permission_codes': ['flow:read']})
            elif change == 'scope':
                revoked = await patch_role(s.admin, s.rid, {'data_scope_type': 'self'})
            elif change == 'contents':
                revoked = await patch_role(s.admin, s.rid, {'field_visibility': {}, 'expected_field_visibility': VISIBLE})
            else:
                revoked = None
            if revoked is not None:
                assert revoked.status_code == 200
        finally:
            await holder.rollback()
            await holder.close()
        response = await asyncio.wait_for(pending, 30)
        after = await flow_state(s)
        print(json.dumps(dict(proof='FLOW_MANAGEMENT_WAIT_ACCESS', operation=operation, change=change,
            status=response.status_code, original_records_unchanged=after == before)))
        assert response.status_code == (normal_status if change == 'none' else 401)
        if change == 'none':
            assert_normal_effect(s, operation, payload, response, before, after)
        else:
            assert after == before
    finally:
        await holder.rollback()
        await holder.close()
        if pending is not None:
            try:
                await asyncio.wait_for(pending, 30)
            except Exception:
                pass
