"""转正、调动正常业务检查；仅由服务器隔离库执行，无认证替换或锁编排。"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.approval import FlowActionLog, FlowCC, FlowInstance, FlowNodeDef, FlowNodeInstance, FlowTemplate, FlowTemplateVersion
from app.models.hr import LifecycleEvent, TransferRecord
from app.models.personnel_effect import PersonnelApprovalEffect
from app.models.system import Department, Employee, Position
from app.services import personnel_approval_effects as effects
from tests.test_hs02_sessions import accounts
from tests.test_training_write_access import training_writer
from tests.test_payroll_transactions import payroll_transactions
from tests.training_approval_fixtures import definition, protected_state, same, training_flow_case



async def configure_role(admin, role_id, changes):
    response = await admin.get('/api/v1/rbac/roles')
    assert response.status_code == 200
    role = next(item for item in response.json() if item['id'] == role_id)
    return await admin.patch(f'/api/v1/rbac/roles/{role_id}', json={
        **changes, 'expected_configuration_token': role['configuration_token'],
        'expected_field_visibility': role['field_visibility'],
    })


@pytest_asyncio.fixture
async def personnel_case(training_flow_case):
    s = training_flow_case
    s.pc_templates, s.pc_positions = {}, []
    try:
        for kind in ('regular', 'transfer', 'resign'):
            async with s.factory() as db:
                assert not await db.scalar(select(FlowTemplate.id).where(FlowTemplate.business_type == kind))
            created = await s.admin.post('/api/v1/flow/templates', json={
                'name': '合成人事审批' + kind, 'business_type': kind,
                'definition': definition(s.tf_reviewer_id)})
            assert created.status_code == 201
            tid = created.json()['id']; s.pc_templates[kind] = tid
            assert (await s.admin.post(f'/api/v1/flow/templates/{tid}/publish', json={})).status_code == 200
        for dept in (s.departments[0], s.departments[1], None):
            created = await s.admin.post('/api/v1/hr/positions', json={
                'code': 'PS-' + uuid4().hex[:14], 'name': '合成人事岗位', 'department_id': dept})
            assert created.status_code == 201
            s.pc_positions.append(created.json()['id'])
        yield s
    finally:
        async with s.factory() as db:
            versions = select(FlowTemplateVersion.id).where(FlowTemplateVersion.template_id.in_(list(s.pc_templates.values())))
            instances = select(FlowInstance.id).where(FlowInstance.template_version_id.in_(versions))
            await db.execute(delete(PersonnelApprovalEffect).where(PersonnelApprovalEffect.instance_id.in_(instances)))
            for model in (FlowActionLog, FlowCC, FlowNodeInstance):
                await db.execute(delete(model).where(model.instance_id.in_(instances)))
            await db.execute(delete(FlowInstance).where(FlowInstance.id.in_(instances)))
            for tid in s.pc_templates.values():
                template = await db.get(FlowTemplate, tid)
                if template is not None:
                    template.current_version_id = None
            await db.flush()
            await db.execute(delete(FlowNodeDef).where(FlowNodeDef.version_id.in_(versions)))
            await db.execute(delete(FlowTemplateVersion).where(FlowTemplateVersion.template_id.in_(list(s.pc_templates.values()))))
            await db.execute(delete(FlowTemplate).where(FlowTemplate.id.in_(list(s.pc_templates.values()))))
            # 这些员工由上层夹具为本例独立创建，不清理公司原有人事流水。
            await db.execute(delete(LifecycleEvent).where(LifecycleEvent.employee_id.in_(s.people[:2])))
            await db.execute(delete(TransferRecord).where(TransferRecord.employee_id.in_(s.people[:2])))
            for eid in s.people[:2]:
                emp = await db.get(Employee, eid)
                if emp is not None and emp.position_id in s.pc_positions:
                    emp.position_id = None
            await db.flush()
            await db.execute(delete(Position).where(Position.id.in_(s.pc_positions)))
            await db.commit()


async def setup_probation(s):
    # 支持性资料准备：已入职且试用中的员工；不伪造当前申请或批准结果。
    async with s.factory() as db:
        emp = await db.get(Employee, s.people[0]); emp.status = 'probation'; await db.commit()


def request_body(s, kind, *, day=None, detail=None):
    data = {'effective_date': (day or effects.shanghai_today()).isoformat(), 'note': '按已确认安排办理'}
    if kind == 'transfer':
        data.update(department_id=s.departments[1], position_id=s.pc_positions[1])
    if detail is not None:
        data = detail
    return {'request_type': kind, 'title': '合成人事申请', 'request_id': str(uuid4()), 'detail': data}


async def submit(s, kind, *, day=None, client=None, detail=None):
    response = await (client or s.tf_worker).post('/api/v1/my/requests', json=request_body(s, kind, day=day, detail=detail))
    assert response.status_code == 201
    return response.json()['instance_id']


async def act(s, iid, action='approve'):
    async with s.factory() as db:
        nid = await db.scalar(select(FlowNodeInstance.id).where(FlowNodeInstance.instance_id == iid,
            FlowNodeInstance.status == 'pending', FlowNodeInstance.assignee_id == s.tf_reviewer_id))
    assert nid is not None
    return await s.tf_reviewer.post(f'/api/v1/my/todo/{nid}/act', json={'action': action, 'comment': '已核对安排'})


async def detail(s, iid, client=None):
    response = await (client or s.tf_worker).get(f'/api/v1/my/requests/{iid}')
    assert response.status_code == 200
    return response.json()


async def state(s):
    async with s.factory() as db:
        result = {}
        for model in (Employee, LifecycleEvent, TransferRecord, PersonnelApprovalEffect):
            where = model.id.in_(s.people[:2]) if model is Employee else model.employee_id.in_(s.people[:2])
            rows = (await db.execute(select(model.__table__).where(where))).mappings().all()
            result[model.__tablename__] = {r['id']: deepcopy(dict(r)) for r in rows}
        return result


async def historical(s):
    value = await protected_state(s)
    # 两个办理对象允许有明确的人事变更；其余员工以及旧成绩、工资、税费仍逐字段核对。
    value['employee'] = {key: row for key, row in value['employee'].items() if row['id'] not in s.people[:2]}
    return value


async def clock(s, monkeypatch):
    # 实际自动运行入口，只把连接工厂限定为本例隔离库；不替换到期办理服务。
    from app.services import personnel_effect_clock
    monkeypatch.setattr(personnel_effect_clock, 'get_sessionmaker', lambda: s.factory)
    await personnel_effect_clock.process_due_changes()


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['regular', 'transfer'])
@pytest.mark.parametrize('offset', [-1, 0])
async def test_approved_today_applies_once_and_keeps_original_payroll_and_results(personnel_case, kind, offset):
    s = personnel_case
    if kind == 'regular':
        await setup_probation(s)
    old = await historical(s); before = await state(s)
    iid = await submit(s, kind, day=effects.shanghai_today()+timedelta(days=offset))
    assert (await detail(s, iid))['personnel_effect'] is None
    same(await state(s), before)
    response = await act(s, iid)
    assert response.status_code == 200 and response.json()['status'] == 'approved'
    result = (await detail(s, iid))['personnel_effect']
    assert result['status'] == 'applied'
    after = await state(s)
    assert len(after['lifecycle_event']) == len(before['lifecycle_event']) + 1
    assert len(after['transfer_record']) == len(before['transfer_record']) + (kind == 'transfer')
    employee = after['employee'][s.people[0]]
    expected = dict(before['employee'][s.people[0]])
    if kind == 'regular': expected['status'] = 'active'
    else: expected.update(department_id=s.departments[1], position_id=s.pc_positions[1])
    expected['updated_at'] = employee['updated_at']
    same(employee, expected)
    event = next(row for row in after['lifecycle_event'].values() if row['approval_instance_id'] == iid)
    assert event['effective_date'].isoformat() == result['effective_date']
    assert (await s.admin.post(f"/api/v1/hr/personnel-effects/{result['id']}/apply", json={})).status_code == 200
    same(await state(s), after)
    cannot_cancel = await s.admin.post(f"/api/v1/hr/personnel-effects/{result['id']}/cancel", json={'reason':'不得撤销已完成人事变更'})
    assert cannot_cancel.status_code == 409
    same(await state(s), after)
    response = await s.admin.get(f'/api/v1/hr/employees/{s.people[0]}')
    assert response.status_code == 200 and len(response.json()['lifecycle']) == len(after['lifecycle_event'])
    same(await historical(s), old)


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['regular', 'transfer'])
async def test_future_approval_waits_for_shanghai_day_then_real_clock_catches_up_once(personnel_case, monkeypatch, kind):
    s = personnel_case
    if kind == 'regular': await setup_probation(s)
    today = effects.shanghai_today(); future = today + timedelta(days=2)
    old = await historical(s); before = await state(s)
    iid = await submit(s, kind, day=future)
    assert (await act(s, iid)).status_code == 200
    pending = (await detail(s, iid))['personnel_effect']
    assert pending['status'] == 'pending'
    early = await s.admin.post(f"/api/v1/hr/personnel-effects/{pending['id']}/apply", json={})
    assert early.status_code == 200 and early.json()['status'] == 'pending' and not early.json()['can_apply']
    same((await state(s))['employee'], before['employee'])
    await clock(s, monkeypatch)
    assert (await detail(s, iid))['personnel_effect']['status'] == 'pending'
    # 只推进业务日历模拟停机后恢复，审批来源和原生效日期均保持。
    monkeypatch.setattr(effects, 'shanghai_today', lambda: future + timedelta(days=3))
    await clock(s, monkeypatch)
    applied = (await detail(s, iid))['personnel_effect']
    assert applied['status'] == 'applied' and applied['effective_date'] == future.isoformat()
    after = await state(s)
    await clock(s, monkeypatch)
    same(await state(s), after)
    response = await s.admin.get(f'/api/v1/hr/employees/{s.people[0]}')
    assert response.status_code == 200
    assert response.json()['lifecycle'][0]['effective_date'] == future.isoformat()
    same(await historical(s), old)


@pytest.mark.asyncio
async def test_changed_conditions_wait_for_hr_without_blocking_other_due_employee(personnel_case, monkeypatch):
    s = personnel_case; future = effects.shanghai_today() + timedelta(days=2); old = await historical(s)
    first = await submit(s, 'transfer', day=future)
    second = await submit(s, 'transfer', day=future, client=s.tf_reviewer)
    assert (await act(s, first)).status_code == (await act(s, second)).status_code == 200
    changed = await s.admin.post(f'/api/v1/hr/employees/{s.people[0]}/lifecycle', json={
        'action': 'transfer', 'effective_date': effects.shanghai_today().isoformat(),
        'department_id': s.departments[1], 'position_id': s.pc_positions[1], 'reason': '另一项已确定的人事安排'})
    assert changed.status_code == 200
    before = await state(s)
    monkeypatch.setattr(effects, 'shanghai_today', lambda: future)
    await clock(s, monkeypatch)
    assert (await detail(s, first))['personnel_effect']['status'] == 'needs_review'
    assert (await detail(s, second, s.tf_reviewer))['personnel_effect']['status'] == 'applied'
    after = await state(s)
    same(after['employee'][s.people[0]], before['employee'][s.people[0]])
    assert len(after['lifecycle_event']) == len(before['lifecycle_event']) + 1
    listing = await s.admin.get('/api/v1/hr/personnel-effects', params={'page': 1, 'page_size': 1})
    assert listing.status_code == 200 and listing.json()['total'] == 2
    assert listing.json()['items'][0]['status'] == 'needs_review'
    same(await historical(s), old)


@pytest.mark.asyncio
async def test_cancel_old_future_arrangement_before_new_approval_and_keep_old_approval(personnel_case, monkeypatch):
    s = personnel_case; future = effects.shanghai_today() + timedelta(days=2); old = await historical(s)
    first = await submit(s, 'transfer', day=future); assert (await act(s, first)).status_code == 200
    original = (await detail(s, first))['personnel_effect']
    second = await submit(s, 'transfer', day=future + timedelta(days=1))
    blocked = await act(s, second)
    assert blocked.status_code == 409
    cancelled = await s.admin.post(f"/api/v1/hr/personnel-effects/{original['id']}/cancel", json={'reason': '重新核定生效日期，原安排取消'})
    assert cancelled.status_code == 200 and cancelled.json()['status'] == 'cancelled'
    assert (await detail(s, first))['status'] == 'approved'
    assert (await act(s, second)).status_code == 200
    monkeypatch.setattr(effects, 'shanghai_today', lambda: future + timedelta(days=2))
    await clock(s, monkeypatch)
    assert (await detail(s, first))['personnel_effect']['status'] == 'cancelled'
    assert (await detail(s, second))['personnel_effect']['status'] == 'applied'
    assert len((await state(s))['lifecycle_event']) == 1
    same(await historical(s), old)


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', ['reject', 'withdraw', 'terminate'])
async def test_unapproved_end_never_changes_employee(personnel_case, operation):
    s = personnel_case; before = await state(s); iid = await submit(s, 'transfer')
    if operation == 'reject': response = await act(s, iid, 'reject')
    elif operation == 'withdraw': response = await s.tf_worker.post(f'/api/v1/my/requests/{iid}/withdraw', json={})
    else: response = await s.tf_reviewer.post(f'/api/v1/flow/instances/{iid}/terminate', json={'reason': '原安排不再办理'})
    assert response.status_code == 200
    same(await state(s), before)


@pytest.mark.asyncio
async def test_rejected_transfer_must_be_resubmitted_and_approved_with_new_date_and_destination(personnel_case):
    s = personnel_case; future = effects.shanghai_today() + timedelta(days=2)
    iid = await submit(s, 'transfer', day=future)
    assert (await act(s, iid, 'reject')).status_code == 200
    changed = {'effective_date': effects.shanghai_today().isoformat(),
               'department_id': s.departments[0], 'position_id': s.pc_positions[0]}
    response = await s.tf_worker.post(f'/api/v1/my/requests/{iid}/resubmit', json={'detail': changed})
    assert response.status_code == 200 and response.json()['status'] == 'pending'
    assert (await detail(s, iid))['personnel_effect'] is None
    assert (await act(s, iid)).status_code == 200
    result = (await detail(s, iid))['personnel_effect']
    assert result['status'] == 'applied'
    assert (await state(s))['employee'][s.people[0]]['position_id'] == s.pc_positions[0]
    assert (await s.tf_worker.post(f'/api/v1/my/requests/{iid}/resubmit', json={'detail': changed})).status_code == 404


@pytest.mark.asyncio
async def test_employee_options_are_names_only_and_retaining_position_requires_valid_department(personnel_case):
    s = personnel_case
    response = await s.tf_worker.get('/api/v1/my/personnel-options', params={'department_id': s.departments[1]})
    assert response.status_code == 200 and set(response.json()) == {'departments', 'positions'}
    for row in response.json()['departments']: assert set(row) == {'id', 'name'}
    for row in response.json()['positions']: assert set(row) == {'id', 'name', 'department_id'}
    assert s.pc_positions[0] not in {r['id'] for r in response.json()['positions']}
    assert {s.pc_positions[1], s.pc_positions[2]} <= {r['id'] for r in response.json()['positions']}
    # 先通过正常直办选择部门专用岗位，再验证省略岗位不能带入其他部门。
    assert (await s.admin.post(f'/api/v1/hr/employees/{s.people[0]}/lifecycle', json={
        'action': 'transfer', 'effective_date': effects.shanghai_today().isoformat(), 'position_id': s.pc_positions[0]})).status_code == 200
    before = await state(s)
    response = await s.tf_worker.post('/api/v1/my/requests', json=request_body(s, 'transfer', detail={
        'effective_date': effects.shanghai_today().isoformat(), 'department_id': s.departments[1]}))
    assert response.status_code == 409
    same(await state(s), before)
    assert (await s.admin.post(f'/api/v1/hr/employees/{s.people[0]}/lifecycle', json={
        'action': 'transfer', 'effective_date': effects.shanghai_today().isoformat(), 'position_id': s.pc_positions[2]})).status_code == 200
    iid = await submit(s, 'transfer', detail={'effective_date': effects.shanghai_today().isoformat(), 'department_id': s.departments[1]})
    assert (await act(s, iid)).status_code == 200
    assert (await state(s))['employee'][s.people[0]]['position_id'] == s.pc_positions[2]


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['regular', 'transfer'])
async def test_future_direct_handling_rejected_and_required_fields_validated(personnel_case, kind):
    s = personnel_case
    if kind == 'regular': await setup_probation(s)
    before = await state(s)
    response = await s.admin.post(f'/api/v1/hr/employees/{s.people[0]}/lifecycle', json={
        'action': 'confirm' if kind == 'regular' else 'transfer', 'effective_date': (effects.shanghai_today()+timedelta(days=1)).isoformat()})
    assert response.status_code == 409 and '审批' in response.json()['message']
    bad = [{}, {'effective_date': 'not-a-date'}, {'effective_date':'2026-02-30'}, {'effective_date':'10000-01-01'}, {'effective_date': '2026-12-01', 'employee_id': s.people[1]}]
    if kind == 'transfer':
        bad += [{'effective_date': '2026-12-01', 'department_id': value} for value in [True, '1', 0, 2147483648]]
    for value in bad:
        response = await s.tf_worker.post('/api/v1/my/requests', json=request_body(s, kind, detail=value))
        assert response.status_code == 422
    early = {'effective_date': '2024-12-31'}
    if kind == 'transfer': early.update(department_id=s.departments[1])
    response = await s.tf_worker.post('/api/v1/my/requests', json=request_body(s, kind, detail=early))
    assert response.status_code == 409 and '入职' in response.json()['message']
    same(await state(s), before)


@pytest.mark.asyncio
async def test_old_free_text_request_remains_readable_but_cannot_change_employee(personnel_case):
    s = personnel_case
    # 准备真实旧格式，不伪造新服务签名或声称旧单经过核对。
    async with s.factory() as db:
        template = await db.get(FlowTemplate, s.pc_templates['transfer'])
        inst = FlowInstance(business_type='transfer', business_id='old-personnel-'+uuid4().hex,
            template_version_id=template.current_version_id, applicant_id=s.uid, status='pending',
            current_node_key='review', form_snapshot={'applicant_employee_id': s.people[0],
                'applicant_name': s.tf_applicant_name, 'title': '旧调动申请', 'note': '原自由填写内容'},
            idempotency_key='old-personnel-'+uuid4().hex)
        db.add(inst); await db.flush(); iid = inst.id
        db.add(FlowNodeInstance(instance_id=iid, node_key='review', node_type='approval', name='核对旧申请',
            assignee_id=s.tf_reviewer_id, status='pending', dedup_key=uuid4().hex+':0'))
        await db.commit()
    before = await state(s)
    assert (await detail(s, iid))['personnel_effect'] is None
    response = await act(s, iid)
    assert response.status_code == 409 and '重新' in response.json()['message']
    same(await state(s), before)


@pytest.mark.asyncio
async def test_role_permissions_amount_independent_and_full_target_scope_control_actions(personnel_case):
    s = personnel_case; iid = await submit(s, 'transfer', day=effects.shanghai_today()+timedelta(days=2))
    assert (await act(s, iid)).status_code == 200
    effect = (await detail(s, iid))['personnel_effect']; before = await state(s)
    configured = await configure_role(s.admin, s.rid, {'permission_codes':['portal:access','employee:read'],
        'data_scope_type':'self', 'field_visibility':{'employee:view_dates':{'personnel':'visible'}}})
    assert configured.status_code == 200
    reader, response = await s.login(); assert response.status_code == 200
    listing = await reader.get('/api/v1/hr/personnel-effects')
    assert listing.status_code == 200 and listing.json()['total'] == 1
    assert not listing.json()['items'][0]['can_apply'] and not listing.json()['items'][0]['can_cancel']
    assert (await reader.post(f"/api/v1/hr/personnel-effects/{effect['id']}/cancel", json={'reason':'无写权限'})).status_code == 403
    configured = await configure_role(s.admin, s.rid, {'permission_codes':['employee:read','employee:write'],
        'data_scope_type':'self','field_visibility':{'employee:view_dates':{'personnel':'visible'}}})
    assert configured.status_code == 200
    limited, response = await s.login(); assert response.status_code == 200
    listing = await limited.get('/api/v1/hr/personnel-effects')
    assert listing.status_code == 200 and not listing.json()['items'][0]['can_cancel']
    assert (await limited.post(f"/api/v1/hr/personnel-effects/{effect['id']}/cancel", json={'reason':'目标部门不在可办理范围'})).status_code == 404
    assert (await limited.get('/api/v1/my/personnel-options')).status_code == 403
    configured = await configure_role(s.admin, s.rid, {'permission_codes':['employee:read'], 'field_visibility':{}})
    assert configured.status_code == 200
    hidden, response = await s.login(); assert response.status_code == 200
    assert (await hidden.get('/api/v1/hr/personnel-effects')).status_code == 403
    same(await state(s), before)


def test_business_day_uses_shanghai_midnight(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 1, 16, 0, tzinfo=timezone.utc).astimezone(tz)
    monkeypatch.setattr(effects, 'datetime', Clock)
    assert effects.shanghai_today().isoformat() == '2026-12-02'


@pytest.mark.asyncio
@pytest.mark.parametrize('change_before_approval', [False, True])
async def test_disabled_destination_requires_hr_review_and_never_applies(personnel_case, monkeypatch, change_before_approval):
    s = personnel_case; future = effects.shanghai_today()+timedelta(days=2)
    iid = await submit(s, 'transfer', day=future); before = await state(s)
    if not change_before_approval:
        assert (await act(s, iid)).status_code == 200
    disabled = await s.admin.patch(f'/api/v1/departments/{s.departments[1]}', json={'status':'disabled'})
    assert disabled.status_code == 200
    options = await s.tf_worker.get('/api/v1/my/personnel-options')
    assert options.status_code == 200 and s.departments[1] not in {r['id'] for r in options.json()['departments']}
    if change_before_approval:
        assert (await act(s, iid)).status_code == 200
    monkeypatch.setattr(effects, 'shanghai_today', lambda: future)
    await clock(s, monkeypatch)
    result = (await detail(s, iid))['personnel_effect']
    assert result['status'] == 'needs_review' and '部门' in result['message']
    after = await state(s)
    for table in ('employee','lifecycle_event','transfer_record'):
        same(after[table], before[table])


@pytest.mark.asyncio
async def test_approval_destination_names_are_trusted_and_follow_content_visibility(personnel_case):
    s = personnel_case; iid = await submit(s, 'transfer', day=effects.shanghai_today()+timedelta(days=2))
    own = await detail(s, iid)
    assert own['form']['target_department_name'] and own['form']['target_position_name']
    todo = await s.tf_reviewer.get('/api/v1/my/todo')
    assert todo.status_code == 200
    readable = next(r for r in todo.json() if r['instance_id'] == iid)
    assert readable['form']['target_department_name'] == own['form']['target_department_name']
    assert readable['form']['target_position_name'] == own['form']['target_position_name']
    bad = request_body(s,'transfer'); bad['detail']['target_department_name'] = '员工自行声称的部门'
    assert (await s.tf_worker.post('/api/v1/my/requests',json=bad)).status_code == 422
    configured = await configure_role(s.admin,s.rid,{'permission_codes':['portal:access','flow:read'],
        'data_scope_type':'self','field_visibility':{}})
    assert configured.status_code == 200
    hidden, response = await s.login(); assert response.status_code == 200
    listing = await hidden.get('/api/v1/flow/instances')
    assert listing.status_code == 200
    row = next(r for r in listing.json()['items'] if r['id'] == iid)
    for name in ('department_id','position_id','target_department_name','target_position_name'):
        assert row['form'][name] == '***'
