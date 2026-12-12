"""验证普通角色办理病假工资规则和人员核定，逐次读取保存结果。"""
import asyncio
from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy import delete, select, text

from app.api.sick_leave_pay import ASSESS, RULES
from app.models.insurance import SiPolicy
from app.models.sick_leave_pay import SickLeavePayAssessment, SickLeavePayBand, SickLeavePayRule
from app.services.attendance_freshness import lock_sources
from tests.rbac_client import patch_role
from tests.test_contract_directory_read_real_role import accounts, contract_directory_reads  # noqa: F401
from tests.test_insurance_piecework_visibility import role_login


ROOT = '/api/v1/payroll/sick-leave'
VISIBLE = {'payroll:view_amount': {'payroll': 'visible'}}
pytestmark = pytest.mark.asyncio


async def test_region_rule_needs_company_scope_and_same_day_changes_keep_versions(contract_directory_reads):
    case = contract_directory_reads
    code = f'SICK-{uuid4().hex[:18]}'
    async with case.factory.begin() as db:
        db.add(SiPolicy(code=code, name='演示参保地', effective_from=date(2026, 1, 1)))
    url = f'{ROOT}/rules'
    regions_url = f'{ROOT}/regions'
    payload = dict(policy_code=code, effective_from='2026-11-01', duration_mode='continuous',
                   bands=[dict(service_from_months=0, duration_to_days='5', pay_percent='50'),
                          dict(service_from_months=0, duration_from_days='5', pay_percent='72.125')],
                   reason='保存示例支付比例', expected_version_id=None)
    try:
        assert (await patch_role(case.a, case.rid, {'data_scope_type': 'dept'})).status_code == 200
        department = await role_login(case, ['payroll:read', RULES], {})
        assert (await department.get(regions_url)).status_code == 403
        assert (await department.post(url, json=payload)).status_code == 403
        assert (await patch_role(case.a, case.rid, {'data_scope_type': 'company'})).status_code == 200
        role = await role_login(case, ['payroll:read', RULES], {})
        profile = await role.get('/api/v1/auth/me')
        assert profile.status_code == 200, profile.text
        me = profile.json()
        assert me['data_scope_unrestricted'] and me['field_visibility'] == {}
        region_params = {'limit': 200}
        regions = await role.get(regions_url, params=region_params)
        assert regions.status_code == 200, regions.text
        assert {'code': code, 'name': '演示参保地'} in regions.json()['items']
        params = {'policy_code': code}
        assert (await role.get(url, params=params)).json()['items'] == []
        saved = await role.post(url, json=payload)
        assert saved.status_code == 201, saved.text
        original = saved.json()
        assert saved.headers['cache-control'] == 'private, no-store'
        assert [row['pay_percent'] for row in original['bands']] == ['50', '72.125']
        assert original['actor_id'] == case.uid

        denied_stale = await role.post(url, json=payload)
        assert denied_stale.status_code == 409
        corrected = payload | dict(expected_version_id=original['id'], duration_mode='none',
            bands=[dict(service_from_months=0, pay_percent='60')], reason='更正为不分时长档')

        for scope, permissions, missing in (
            ('company', [RULES], 'payroll:read'),
            ('company', ['payroll:read'], RULES),
            ('dept', ['payroll:read', RULES], RULES),
        ):
            changed = await patch_role(case.a, case.rid, {'data_scope_type': scope})
            assert changed.status_code == 200, changed.text
            restricted = await role_login(case, permissions, VISIBLE)
            profile = await restricted.get('/api/v1/auth/me')
            assert profile.status_code == 200, profile.text
            me = profile.json()
            assert me['user_id'] == case.uid and not me['is_super']
            assert set(me['permissions']) == set(permissions)
            assert me['data_scope_unrestricted'] == (scope == 'company')
            assert me['field_visibility'] == VISIBLE
            for method, path, options in (
                ('GET', regions_url, {'params': region_params}),
                ('GET', url, {'params': params}),
                ('POST', url, {'json': corrected}),
            ):
                denied = await restricted.request(method, path, **options)
                assert denied.status_code == 403, (scope, permissions, method, path, denied.text)
                assert (denied.json()['code'], denied.json()['permission']) == ('FORBIDDEN', missing)

            independent, login = await case.login(is_admin=True)
            assert login.status_code == 200, login.text
            assert independent.cookies['session_id'] != restricted.cookies['session_id']
            recovered = await independent.get(url, params=params)
            assert recovered.status_code == 200, recovered.text
            assert recovered.json() == {'items': [original], 'has_more': False}

        assert (await patch_role(case.a, case.rid, {'data_scope_type': 'company'})).status_code == 200
        role = await role_login(case, ['payroll:read', RULES], {})
        second = await role.post(url, json=corrected)
        assert second.status_code == 201, second.text
        assert second.json()['version'] == 2
        independently, response = await case.login()
        assert response.status_code == 200
        assert independently.cookies['session_id'] != role.cookies['session_id']
        recovered = await independently.get(url, params=params)
        assert recovered.status_code == 200
        assert recovered.json() == {'items': [second.json(), original], 'has_more': False}
        first_page = (await independently.get(url, params=params | {'limit': 1})).json()
        assert first_page == {'items': [second.json()], 'has_more': True}
        next_page = (await independently.get(url, params=params | {'limit': 1, 'offset': 1})).json()
        assert next_page == {'items': [original], 'has_more': False}
        regions = await independently.get(regions_url, params=region_params)
        assert regions.status_code == 200
        assert any(item == {'code': code, 'name': '演示参保地'} for item in regions.json()['items'])
    finally:
        async with case.factory.begin() as db:
            ids = select(SickLeavePayRule.id).where(SickLeavePayRule.policy_code == code)
            await db.execute(delete(SickLeavePayBand).where(SickLeavePayBand.rule_id.in_(ids)))
            await db.execute(delete(SickLeavePayRule).where(SickLeavePayRule.policy_code == code))
            await db.execute(delete(SiPolicy).where(SiPolicy.code == code))


async def test_employee_assessment_requires_amount_permission_and_respects_department(contract_directory_reads):
    case = contract_directory_reads
    own_department, outside = case.cd_people
    own_url = f'{ROOT}/employees/{own_department}/assessments'
    outside_url = f'{ROOT}/employees/{outside}/assessments'
    payload = dict(effective_from='2026-11-01', service_months=36, monthly_base='7200.00',
                   source='已核对工龄和病假工资基数', reason='申请生效', expected_version_id=None)
    try:
        assert (await patch_role(case.a, case.rid, {'data_scope_type': 'dept'})).status_code == 200
        only_read = await role_login(case, ['payroll:read'], VISIBLE)
        assert (await only_read.get(own_url)).status_code == 403
        hidden = await role_login(case, ['payroll:read', ASSESS], {})
        assert (await hidden.get(own_url)).status_code == 403
        assert (await hidden.post(own_url, json=payload)).status_code == 403

        specialist = await role_login(case, ['payroll:read', ASSESS], VISIBLE)
        assert (await specialist.get(own_url)).json()['items'] == []
        assert (await specialist.get(outside_url)).status_code == 404
        assert (await specialist.post(outside_url, json=payload)).status_code == 404
        created = await specialist.post(own_url, json=payload)
        assert created.status_code == 201, created.text
        original = created.json()
        assert original['monthly_base'] == '7200.00' and original['version'] == 1
        assert original['actor_id'] == case.uid
        assert (await specialist.post(own_url, json=payload)).status_code == 409

        changed = await specialist.post(own_url, json=payload | dict(monthly_base='7500.00',
            reason='补充核定资料后更正', expected_version_id=original['id']))
        assert changed.status_code == 201, changed.text
        assert changed.json()['version'] == 2
        independently, response = await case.login()
        assert response.status_code == 200
        assert independently.cookies['session_id'] != specialist.cookies['session_id']
        history = await independently.get(own_url)
        assert history.status_code == 200
        assert history.json() == {'items': [changed.json(), original], 'has_more': False}
        outside_history = (await case.a.get(outside_url)).json()
        assert outside_history == {'items': [], 'has_more': False}
        assert (await patch_role(case.a, case.rid, {'permission_codes': ['payroll:read']})).status_code == 200
        denied = await specialist.post(own_url, json=payload | {'expected_version_id': changed.json()['id']})
        assert denied.status_code in (401, 403)
        assert (await case.a.get(own_url)).json() == history.json()
    finally:
        async with case.factory.begin() as db:
            await db.execute(delete(SickLeavePayAssessment).where(
                SickLeavePayAssessment.employee_id.in_(case.cd_people)))


@pytest.mark.parametrize('permission_change', [
    {'permission_codes': ['payroll:read']},
    {'field_visibility': {}, 'expected_field_visibility': VISIBLE},
])
async def test_waiting_assessment_rechecks_current_role_before_creating_a_version(
    contract_directory_reads, permission_change,
):
    case = contract_directory_reads
    employee_id = case.cd_people[0]
    url = f'{ROOT}/employees/{employee_id}/assessments'
    payload = dict(effective_from='2026-11-01', service_months=36, monthly_base='7200.00',
                   source='隔离测试核对已确认的工龄及金额', reason='需要重新核对', expected_version_id=None)
    assert (await patch_role(case.a, case.rid, {'data_scope_type': 'dept'})).status_code == 200
    specialist = await role_login(case, ['payroll:read', ASSESS], VISIBLE)
    assert (await specialist.get(url)).json() == {'items': [], 'has_more': False}

    async def observe_wait(holder_pid):
        while True:
            async with case.factory() as observer:
                waiter = await observer.scalar(text(
                    'SELECT EXISTS (SELECT 1 FROM pg_stat_activity WHERE datname = current_database() '
                    "AND wait_event_type = 'Lock' AND :holder = ANY(pg_blocking_pids(pid)))"
                ), {'holder': holder_pid})
            if waiter:
                return
            await asyncio.sleep(.02)

    request = None
    try:
        async with case.factory.begin() as holder:
            await lock_sources(holder)
            holder_pid = await holder.scalar(text('SELECT pg_backend_pid()'))
            request = asyncio.create_task(specialist.post(url, json=payload))
            await asyncio.wait_for(observe_wait(holder_pid), timeout=15)
            changed = await patch_role(case.a, case.rid, permission_change)
            assert changed.status_code == 200, changed.text
        reply = await asyncio.wait_for(request, timeout=15)
        assert reply.status_code in (401, 403)
        independent, response = await case.login(is_admin=True)
        assert response.status_code == 200
        assert independent.cookies['session_id'] != specialist.cookies['session_id']
        recovered = await independent.get(url)
        assert recovered.status_code == 200
        assert recovered.json() == {'items': [], 'has_more': False}
    finally:
        if request is not None and not request.done():
            await asyncio.gather(request, return_exceptions=True)
        async with case.factory.begin() as db:
            await db.execute(delete(SickLeavePayAssessment).where(SickLeavePayAssessment.employee_id == employee_id))
