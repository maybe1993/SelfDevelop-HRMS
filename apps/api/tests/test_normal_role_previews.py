"""用实际配置角色打开考勤、工资和审批预览；复用既有隔离业务资料。"""
from contextlib import asynccontextmanager
import secrets

import httpx
import pytest
from sqlalchemy import select

from app.api.deps import get_current_principal
from app.core.security import hash_password
from app.main import app
from app.models.system import Permission, Role, RolePermission, User, UserRole
from tests.test_business_trip_preview import trip_sample
from tests.test_exempt_full_preview import full
from tests.test_overtime_cap import cap, approved, basis, expanded, force_save, FORCE, BASE as CAP_URL, DAY
from tests.test_outing_punch_overlap import (
    overlap_sample, execution, minute_sample, version_preview, preview_sample, public, completion, requests_sample, sample,
)
from tests.test_day_period_waiting_access import accounts, payroll_transactions, day_period_writer, lock_body
from tests.test_flow_management_waiting_access import flow_writer
from tests.test_normal_role_business_actions import confirm_actor, record
from tests.rbac_client import patch_role, patch_user, post_account, role_body
from tests.test_browser_punch_import_waiting_access import browser_import_writer
from tests.test_payroll_remaining_waiting_access import payroll_writer
from tests.test_schedule_named_versions_waiting_access import (
    named_version_writer, schedule_named_writer, schedule_version_command,
)


@asynccontextmanager
async def configured_reader(s, permissions=None):
    if permissions is None:
        permissions = ['attendance:read','attendance:write','attendance:calculate','attendance:overtime_rule_manage']
    prefix = 'RCHK-'+secrets.token_hex(5)
    role = Role(code=prefix, name='演示设置管理员', data_scope_type='company',
                is_super=False, field_visibility={}, status='active')
    password = secrets.token_hex(16)
    user = User(username=prefix, password_hash=hash_password(password), status='active', must_change_password=False)
    s.db.add_all([role,user])
    await s.db.flush()
    for code in permissions:
        value = await s.db.scalar(select(Permission).where(Permission.code==code))
        if value is None:
            value=Permission(code=code, name='演示考勤设置',module='attendance')
            s.db.add(value)
            await s.db.flush()
        s.db.add(RolePermission(role_id=role.id,permission_id=value.id))
    s.db.add(UserRole(user_id=user.id,role_id=role.id))
    await s.db.commit()
    previous = app.dependency_overrides.pop(get_current_principal,None)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='https://session.test',
                                     headers={'Origin':'https://session.test'}) as actor:
            login = await actor.post('/api/v1/auth/login',json={'username':prefix,'password':password})
            assert login.status_code==200,login.text
            actor.headers['X-CSRF-Token']=actor.cookies['csrf_token']
            assert await confirm_actor(actor)
            record('login_configured_admin',login,True)
            try:
                yield actor
            finally:
                logout=await actor.post('/api/v1/auth/logout')
                assert logout.status_code==200,logout.text
                record('logout_configured_admin',logout,True)
    finally:
        if previous is not None:
            app.dependency_overrides[get_current_principal]=previous


async def preview(actor,path,payload,operation):
    company=await confirm_actor(actor)
    result=await actor.post(path,json=payload)
    assert result.status_code==200,result.text
    assert isinstance(result.json(),dict) and result.json()
    record(operation,result,company)
    return result.json()


@pytest.mark.asyncio
async def test_outing_previews(minute_sample):
    s=minute_sample
    await s.approved()
    async with configured_reader(s) as actor:
        result=await preview(actor,'/api/v1/attendance/rule-versions/preview',
                             {'employee_id':s.people[0].id,'work_date':'2026-12-02','rule_type':'workday'},
                             'overtime_rule_for_worker')
        assert 'selected' in result
        await preview(actor,'/api/v1/attendance/settings/public-outing-preview',s.preview_body,'outing_preview')
        base='/api/v1/attendance/public-outing-rule-versions'
        body={k:v for k,v in s.mbody.items() if k!='business_type'}
        await preview(actor,base+'/preview',body,'outing_version_preview')
        await preview(actor,base+'/minute-trial',s.mbody,'outing_statistical_minutes')


@pytest.mark.asyncio
async def test_approved_business_trip_coverage(trip_sample):
    s=trip_sample
    await s.trip()
    async with configured_reader(s) as actor:
        await preview(actor,'/api/v1/attendance/public-outing-rule-versions/trip-preview',s.tbody,'trip_preview')


@pytest.mark.asyncio
async def test_outing_cards_overlap(overlap_sample):
    s=overlap_sample
    await s.ostart()
    async with configured_reader(s) as actor:
        await preview(actor,'/api/v1/attendance/outing-execution/punch-overlap-preview',s.obody,'punch_overlap')


@pytest.mark.asyncio
async def test_leave_exempt_full_attendance(full):
    s=full
    await s.approved('leave',start_time='14:00',end_time='15:00',days='0.125')
    async with configured_reader(s) as actor:
        values=await preview(actor,'/api/v1/attendance/exempt-review-versions/full-preview',s.full_body,'exempt_preview')
        assert values['complete'] and values['rows'][0]['candidate_minutes']==480


@pytest.mark.asyncio
async def test_overtime_cap_three_previews(cap):
    s=cap
    saved=await force_save(s)
    payload={'source_id':s.cap_source.id,'period_id':s.cap_period.id,'employee_ids':[s.eid],
             'start_date':str(DAY),'end_date':str(DAY)}
    async with configured_reader(s) as actor:
        await preview(actor,CAP_URL,payload,'overtime_cap_check')
        await preview(actor,FORCE+'/preview',payload,'overtime_cap_plan')
        await preview(actor,f"{FORCE}/{saved['id']}/preview",{},'overtime_cap_version')


@pytest.mark.asyncio
async def test_schedule_calendar_before_saving(schedule_named_writer):
    s=schedule_named_writer
    path,body,_=await schedule_version_command(s,'calendar_create')
    for key in ['expected_basis_digest','expected_source_digest']:
        body.pop(key)
    values=await preview(s.dp_worker,path+'/preview',body,'calendar_preview')
    assert len(values['days'])==1


@pytest.mark.asyncio
async def test_overtime_day_and_attendance_period(day_period_writer):
    s=day_period_writer
    manager=s.dp_worker
    await preview(manager,'/api/v1/attendance/settings/period-locks/preview',lock_body(s),'period_lock_preview')
    day=lock_body(s)['start_date']
    await preview(manager,'/api/v1/attendance/settings/day-policies/preview',
                  {'employee_id':s.eid,'work_date':day},'day_rule_preview')


@pytest.mark.asyncio
async def test_role_validates_approval_template(flow_writer):
    s=flow_writer
    result=await preview(s.worker,f'/api/v1/flow/templates/{s.flow_templates[0]}/validate',{},'validate_template')
    assert isinstance(result['ok'],bool) and isinstance(result['errors'],list)


@pytest.mark.asyncio
async def test_role_validates_salary_scheme(payroll_writer):
    s=payroll_writer
    await preview(s.payroll_worker,f'/api/v1/payroll/schemes/{s.payroll_scheme}/validate',{},'validate_salary_scheme')


@pytest.mark.asyncio
async def test_system_admin_creates_role_and_staff_accounts(sample):
    s=sample
    suffix=secrets.token_hex(6)
    password=secrets.token_hex(16)
    async with configured_reader(s,['system:rbac']) as actor:
        response=await actor.post('/api/v1/rbac/roles',json={'code':'staff_'+suffix,'name':'演示员工',
            'permission_codes':['employee:read'],'data_scope_type':'self'})
        assert response.status_code==201,response.text
        rid=response.json()['id']
        record('create_portal_role',response,True)
        response=await patch_role(actor,rid,{'name':'演示只读员工'})
        assert response.status_code==200,response.text
        record('rename_portal_role',response,True)
        body=await role_body(actor,rid,{'permission_codes':['portal:access']})
        response=await actor.post(f'/api/v1/rbac/roles/{rid}/permissions',json=body)
        assert response.status_code==200,response.text
        record('grant_role_permissions',response,True)
        response=await post_account(actor,'/api/v1/rbac/users',{'username':'employee_'+suffix,
            'password':password,'employee_id':s.people[0].id,'role_ids':[rid]})
        assert response.status_code==201,response.text
        uid=response.json()['id']
        record('create_staff_account',response,True)
        response=await patch_user(actor,uid,{'display_name':'演示员工本人','role_ids':[rid]})
        assert response.status_code==200,response.text
        record('save_staff_account',response,True)
        response=await post_account(actor,'/api/v1/rbac/users/match-employees',{'password':password,'role_ids':[rid]})
        assert response.status_code==200 and response.json()['created']>0,response.text
        record('match_staff_accounts',response,True)
        updated=(await actor.get('/api/v1/rbac/users',params={'user_id':uid})).json()['items'][0]
        assert updated['display_name']=='演示员工本人' and [entry['id'] for entry in updated['roles']]==[rid]


@pytest.mark.asyncio
async def test_employee_changes_password_and_signs_in_again(accounts):
    s=accounts
    actor,login=await s.login()
    assert login.status_code==200
    company=await confirm_actor(actor)
    response=await actor.post('/api/v1/auth/change-password',json={'old_password':s.password,'new_password':s.new})
    assert response.status_code==200,response.text
    actor,new_login=await s.login(pw=s.new)
    assert new_login.status_code==200
    assert await confirm_actor(actor)==company
    record('employee_changes_password',response,company)


@pytest.mark.asyncio
async def test_punch_preview_and_import(browser_import_writer):
    s=browser_import_writer
    actor=s.bi_worker
    role=await confirm_actor(actor)
    previewed=await actor.post('/api/v1/attendance/import/precheck',json={'records':s.bi_records})
    assert previewed.status_code==200 and previewed.json()['success_rows']>0,previewed.text
    record('check_punch_import',previewed,role)
    body={'client_batch_no':s.bi_batch,'source_system':s.bi_source,'mapping_version':'v1','records':s.bi_records}
    saved=await actor.post('/api/v1/attendance/import/punches',json=body)
    assert saved.status_code==200 and saved.json()['success_rows']==previewed.json()['success_rows'],saved.text
    record('import_punch_records',saved,role)
