"""已保存考勤方案的读取矩阵；真实Cookie，正常资料200后再核功能和范围。"""
import pytest

from tests.rbac_client import patch_role
from tests.named_version_waiting_helpers import (
    accounts, payroll_transactions, day_period_writer, named_version_writer,  # noqa: F401
    named_version_state, post_ok,
)
from tests.test_schedule_named_versions_waiting_access import (
    schedule_named_writer, schedule_version_command, VERSIONS,
)
from tests.test_public_named_versions_waiting_access import (
    public_named_writer, public_named_command, PUBLIC_REVIEW, EXEMPT_REVIEW,
)
from tests.test_day_period_waiting_access import day_body, day_period_state, DAY_ROOT, LOCK_ROOT
from tests.test_training_write_access import training_writer  # noqa: F401
from tests.test_overtime_rules_waiting_access import (
    overtime_writer, prepare, request_case, state as overtime_state, CAPS,
)


async def manager_reads(s, paths, root, identifier, snapshot=named_version_state):
    """正常角色回读实际对象，与正常管理员响应相同；拒绝不使用未知编号。"""
    expected = {}
    for path in paths:
        response = await s.admin.get(path)
        assert response.status_code == 200
        expected[path] = response.json()
    assert identifier in {row['id'] for row in expected[root]}
    before = await snapshot(s)
    for permissions, scope, status in [(['attendance:write'], 'company', 200),
                                      (['attendance:write'], 'self', 404),
                                      (['attendance:read'], 'company', 403)]:
        changed = await patch_role(s.admin, s.rid, dict(permission_codes=permissions, data_scope_type=scope))
        assert changed.status_code == 200
        reader, response = await s.login()
        assert response.status_code == 200 and reader.cookies.get('session_id')
        for path in paths:
            response = await reader.get(path)
            assert response.status_code == status
            if status == 200:
                assert response.json() == expected[path]
        # 账号授权变动另计；原计划/来源、手工考勤及工资税费所有字段不变。
        assert await snapshot(s) == before


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['calendar', 'edit', 'overlap', 'week', 'period'])
async def test_saved_schedule_versions_read_with_real_company_and_limited_roles(schedule_named_writer, kind):
    s = schedule_named_writer
    path, body, status = await schedule_version_command(s, kind + '_create')
    row = await post_ok(s.admin, path, body, status)
    root = VERSIONS[kind][0]
    paths = [root]
    if kind == 'calendar':
        paths.append(f"{root}/{row['id']}/preview")
    else:
        paths.append(f"{root}/sources/{body['source_id']}")
    if kind == 'period':
        paths.append(f"{root}/periods/{body['period_id']}")
    await manager_reads(s, paths, root, row['id'])


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', ['public_review_create', 'exempt_review_create',
    'outing_create', 'trip_create', 'exempt_create', 'public_create'])
async def test_saved_public_versions_read_with_real_company_and_limited_roles(public_named_writer, operation):
    s = public_named_writer
    command, _ = await public_named_command(s, operation)
    root, body, status = command
    row = await post_ok(s.admin, root, body, status)
    paths = [root]
    if root in [PUBLIC_REVIEW, EXEMPT_REVIEW]:
        paths.append(f"{root}/sources/{body['source_id']}")
    await manager_reads(s, paths, root, row['id'])


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['day', 'lock'])
async def test_saved_day_plan_and_period_lock_read_real_roles(day_period_writer, kind):
    s = day_period_writer
    if kind == 'day':
        row = await post_ok(s.admin, DAY_ROOT, day_body(s), 201)
        root, identifier = DAY_ROOT, row['id']
    else:
        root, identifier = LOCK_ROOT, s.dp_keep_lock
    await manager_reads(s, [root], root, identifier, snapshot=day_period_state)


@pytest.mark.asyncio
async def test_saved_overtime_cap_read_real_company_and_limited_roles(overtime_writer):
    s = overtime_writer
    await prepare(s, 'cap_create')
    method, path, body, _, _, _ = await request_case(s, 'cap_create')
    assert method == 'POST' and path == CAPS
    row = await post_ok(s.admin, path, body, 201)
    await manager_reads(s, [CAPS], CAPS, row['id'], snapshot=overtime_state)
