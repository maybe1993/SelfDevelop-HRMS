"""真实角色办理培训审批；仅服务器隔离资料，不替换认证或预留服务。"""
from copy import deepcopy
from datetime import date, timedelta
import secrets
from uuid import uuid4

import pytest_asyncio
from sqlalchemy import delete, select

from app.models.approval import FlowActionLog, FlowCC, FlowInstance, FlowNodeDef, FlowNodeInstance, FlowTemplate, FlowTemplateVersion
from app.models.attendance import DailyAttendance, PunchRecord, ShiftSchedule
from app.models.hr import SalaryProfile
from app.models.insurance import EmployeeInsurance
from app.models.payroll import PayrollDetail, PayrollDetailItem, PayrollTask, TaxLedger
from app.models.system import DataScopeRule, Employee, Role, RolePermission, User, UserRole
from app.models.training import TrainingEnrollment, TrainingPlan, TrainingPlanCourse, TrainingReservation
from tests.rbac_client import patch_role, post_account


def definition(reviewer, *, mode='review'):
    config = {'auto_pass_same_person': False, 'auto_pass_approved': False}
    end = {'id': 'end', 'name': '结束', 'type': 'end'}
    review = {'id': 'review', 'name': '培训负责人审批', 'type': 'approval',
              'approver_rule': {'type': 'specified_user', 'user_ids': [reviewer]}}
    if mode == 'notify_end':
        nodes = [{'id': 'notice', 'name': '流程通知', 'type': 'notify'}, end]
    elif mode == 'auto_same':
        config['auto_pass_same_person'] = True
        nodes = [review, end]
    elif mode in ('empty_skip', 'empty_terminate'):
        nodes = [{**review, 'approver_rule': {'type': 'role', 'role': 'no_training_role_' + uuid4().hex[:12]},
                  'empty_action': 'auto_skip' if mode == 'empty_skip' else 'terminate'}, end]
    elif mode == 'terminate_after_review':
        nodes = [review, {'id': 'missing', 'name': '未设置负责人的后续节点', 'type': 'approval',
            'approver_rule': {'type': 'role', 'role': 'no_training_role_' + uuid4().hex[:12]},
            'empty_action': 'terminate'}, end]
    else:
        nodes = [review, end]
    return {'nodes': nodes, 'config': config}


async def publish_definition(s, value):
    response = await s.admin.put(f'/api/v1/flow/templates/{s.tf_template}', json={'definition': value})
    assert response.status_code == 200, response.text
    response = await s.admin.post(f'/api/v1/flow/templates/{s.tf_template}/publish', json={})
    assert response.status_code == 200, response.text


async def portal_login(s, permissions=('portal:access',)):
    response = await patch_role(s.admin, s.rid, {'permission_codes': list(permissions), 'data_scope_type': 'self'})
    assert response.status_code == 200
    client, response = await s.login()
    assert response.status_code == 200
    me = await client.get('/api/v1/auth/me')
    assert me.status_code == 200 and not me.json()['is_super']
    assert set(me.json()['permissions']) == set(permissions)
    return client


async def protected_state(s):
    details = select(PayrollDetail.id).where(PayrollDetail.task_id.in_(s.tids))
    conditions = [
        (Employee, Employee.id.in_([*s.people, s.eid])),
        (TrainingPlan, TrainingPlan.id == s.plan),
        (TrainingEnrollment, TrainingEnrollment.plan_id == s.plan),
        (SalaryProfile, SalaryProfile.employee_id == s.eid),
        (EmployeeInsurance, EmployeeInsurance.employee_id == s.eid),
        (PayrollTask, PayrollTask.id.in_(s.tids)),
        (PayrollDetail, PayrollDetail.task_id.in_(s.tids)),
        (PayrollDetailItem, PayrollDetailItem.detail_id.in_(details)),
        (TaxLedger, TaxLedger.employee_id == s.eid),
        (DailyAttendance, DailyAttendance.employee_id == s.eid),
        (PunchRecord, PunchRecord.employee_id == s.eid),
        (ShiftSchedule, ShiftSchedule.employee_id == s.eid),
    ]
    async with s.factory() as db:
        result = {}
        for model, where in conditions:
            rows = (await db.execute(select(model.__table__).where(where))).mappings().all()
            keys = [column.name for column in model.__table__.primary_key.columns]
            result[model.__tablename__] = {tuple(row[key] for key in keys): deepcopy(dict(row)) for row in rows}
        return result


async def flow_state(s):
    versions = select(FlowTemplateVersion.id).where(FlowTemplateVersion.template_id == s.tf_template)
    instances = select(FlowInstance.id).where(FlowInstance.template_version_id.in_(versions))
    checks = [(FlowInstance, FlowInstance.id.in_(instances)),
        (FlowNodeInstance, FlowNodeInstance.instance_id.in_(instances)),
        (FlowActionLog, FlowActionLog.instance_id.in_(instances)),
        (FlowCC, FlowCC.instance_id.in_(instances)),
        (TrainingReservation, TrainingReservation.instance_id.in_(instances)),
        (TrainingEnrollment, TrainingEnrollment.plan_id.in_(s.tf_plans))]
    result = {}
    async with s.factory() as db:
        for model, where in checks:
            rows = (await db.execute(select(model.__table__).where(where))).mappings().all()
            result[model.__tablename__] = {row['id']: deepcopy(dict(row)) for row in rows}
    return result


def same(actual, expected, message='原成绩、工资税费或审批资料有意外变化'):
    unchanged = actual == expected
    assert unchanged, message


@pytest_asyncio.fixture
async def training_flow_case(training_writer, payroll_transactions, request):
    s = training_writer
    assert s is payroll_transactions
    s.tf_template = s.tf_reviewer_role = s.tf_reviewer_id = None
    s.tf_plans = []
    try:
        # 两份旧资料均由正常业务形成，不能用空表表示历史已保护。
        grade = await s.admin.post(f'/api/v1/training/enrollments/{s.entry}/record', params={'status': 'completed', 'score': 87}, json={})
        assert grade.status_code == 200, grade.text
        locked = await s.a.post(f'/api/v1/payroll/tasks/{s.tids[0]}/lock', json={})
        assert locked.status_code == 200, locked.text
        s.tf_worker = await portal_login(s)
        prefix = 'tflow_' + uuid4().hex[:12]
        created = await s.admin.post('/api/v1/rbac/roles', json=dict(code=prefix, name='合成培训审批经办',
            permission_codes=['portal:access', 'flow:read', 'flow:write'], data_scope_type='company',
            field_visibility={'flow:view_other_sensitive': {'approval': 'visible'}, **getattr(request, 'param', {})}))
        assert created.status_code == 201, created.text
        s.tf_reviewer_role = created.json()['id']
        old_password, new_password = secrets.token_hex(12), secrets.token_hex(12)
        created = await post_account(s.admin, '/api/v1/rbac/users', dict(username=prefix,
            password=old_password, employee_id=s.people[1], role_ids=[s.tf_reviewer_role]))
        assert created.status_code == 201, created.text
        s.tf_reviewer_id = created.json()['id']
        s.tf_reviewer = s.client()

        async def login(password):
            response = await s.tf_reviewer.post('/api/v1/auth/login', json={'username': prefix, 'password': password})
            assert response.status_code == 200
            s.tf_reviewer.headers['X-CSRF-Token'] = s.tf_reviewer.cookies.get('csrf_token')

        await login(old_password)
        response = await s.tf_reviewer.post('/api/v1/auth/change-password', json={'old_password': old_password, 'new_password': new_password})
        assert response.status_code == 200
        await login(new_password)
        s.tf_relogin = lambda: login(new_password)
        me = await s.tf_reviewer.get('/api/v1/auth/me')
        assert me.status_code == 200 and not me.json()['is_super']
        assert set(me.json()['permissions']) == {'portal:access', 'flow:read', 'flow:write'}
        for approval_required in (True, True, False):
            created = await s.admin.post('/api/v1/training/plans', json=dict(course_id=s.course,
                title='培训审批流程合成计划' + str(len(s.tf_plans)), training_date=(date.today() + timedelta(days=30)).isoformat(),
                capacity=3, approval_required=approval_required))
            assert created.status_code == 201, created.text
            plan = created.json()['plan_id']; s.tf_plans.append(plan)
            assert (await s.admin.post(f'/api/v1/training/plans/{plan}/publish', json={})).status_code == 200
        templates = await s.admin.get('/api/v1/flow/templates'); assert templates.status_code == 200
        assert not any(row['business_type'] == 'training' for row in templates.json()), '隔离库已有培训模板，不覆盖原资料'
        created = await s.admin.post('/api/v1/flow/templates', json=dict(business_type='training', name=prefix,
            definition=definition(s.tf_reviewer_id)))
        assert created.status_code == 201, created.text
        s.tf_template = created.json()['id']
        assert (await s.admin.post(f'/api/v1/flow/templates/{s.tf_template}/publish', json={})).status_code == 200
        baseline = await protected_state(s)
        s.tf_applicant_name = baseline['employee'][(s.people[0],)]['name']
        assert baseline['training_enrollment'][(s.entry,)]['score'] == 87
        assert baseline['payroll_task'][(s.tids[0],)]['status'] == 'locked' and baseline['tax_ledger']
        yield s
    finally:
        if s.tf_reviewer_id is not None:
            from app.core.session import invalidate_sessions_for_users
            await invalidate_sessions_for_users(s.redis, [s.tf_reviewer_id])
        async with s.factory() as db:
            if s.tf_template is not None:
                versions = select(FlowTemplateVersion.id).where(FlowTemplateVersion.template_id == s.tf_template)
                instances = select(FlowInstance.id).where(FlowInstance.template_version_id.in_(versions))
                await db.execute(delete(TrainingReservation).where(TrainingReservation.instance_id.in_(instances)))
                for model in (FlowActionLog, FlowCC, FlowNodeInstance):
                    await db.execute(delete(model).where(model.instance_id.in_(instances)))
                await db.execute(delete(FlowInstance).where(FlowInstance.id.in_(instances)))
                template = await db.get(FlowTemplate, s.tf_template)
                template.current_version_id = None; await db.flush()
                await db.execute(delete(FlowNodeDef).where(FlowNodeDef.version_id.in_(versions)))
                await db.execute(delete(FlowTemplateVersion).where(FlowTemplateVersion.template_id == s.tf_template))
                await db.delete(template)
            if s.tf_plans:
                await db.execute(delete(TrainingEnrollment).where(TrainingEnrollment.plan_id.in_(s.tf_plans)))
                await db.execute(delete(TrainingPlanCourse).where(TrainingPlanCourse.plan_id.in_(s.tf_plans)))
                await db.execute(delete(TrainingPlan).where(TrainingPlan.id.in_(s.tf_plans)))
            if s.tf_reviewer_id is not None:
                await db.execute(delete(UserRole).where(UserRole.user_id == s.tf_reviewer_id))
                await db.execute(delete(User).where(User.id == s.tf_reviewer_id))
            if s.tf_reviewer_role is not None:
                await db.execute(delete(RolePermission).where(RolePermission.role_id == s.tf_reviewer_role))
                await db.execute(delete(DataScopeRule).where(DataScopeRule.role_id == s.tf_reviewer_role))
                await db.execute(delete(Role).where(Role.id == s.tf_reviewer_role))
            await db.commit()
