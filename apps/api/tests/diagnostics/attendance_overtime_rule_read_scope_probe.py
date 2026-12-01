"""经典加班规则目录的读取边界观察；需服务器显式选文件，不作为范围通过。"""
import json

import pytest

from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_training_write_access import training_writer  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401
from tests.test_overtime_rules_waiting_access import overtime_writer, state, RULES
from tests.test_attendance_core_read_roles import login_reader


@pytest.mark.asyncio
async def test_classic_rule_catalog_function_and_scope_observation(overtime_writer):
    s = overtime_writer
    before = await state(s)
    ids = set(s.ot_rules)
    company = await login_reader(s, ['attendance:read'])
    response = await company.get(RULES)
    assert response.status_code == 200
    assert {row['id'] for row in response.json() if row['id'] in ids} == ids
    limited = await login_reader(s, ['attendance:read'], 'self')
    response = await limited.get(RULES)
    assert response.status_code == 200
    visible = [row for row in response.json() if row['id'] in ids]
    # 只记录既有人员绑定配置在本人范围下的实际行为，不在测试中自订范围口径。
    # 观察成功不是范围授权通过；是否属于允许共享的目录由主任务核对原设计。
    has_foreign_assignment = any(row['scope_type'] == 'employee'
        and any(eid != s.people[0] for eid in row['scope_values']) for row in visible)
    denied = await login_reader(s, ['portal:access'])
    assert (await denied.get(RULES)).status_code == 403
    after = await state(s)
    assert after == before
    print(json.dumps(dict(proof='OVERTIME_RULE_READ_SCOPE_OBSERVATION',
        company_visible_fixture_rules=len(ids), self_visible_fixture_rules=len(visible),
        self_visible_foreign_employee_assignment=has_foreign_assignment,
        function_denied=True, all_business_fields_unchanged=after == before,
        scope_acceptance='NEEDS_REVIEW')))
