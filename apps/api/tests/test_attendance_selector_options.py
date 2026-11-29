"""考勤专用选项按模块授权和员工范围返回，不开放完整组织或人事档案。"""
import pytest
from app.models.system import Department, Position
from tests.test_hs01_scope import sample
from tests.test_company_attendance_scope import fingerprint


@pytest.mark.asyncio
@pytest.mark.parametrize('scope,permission,departments,positions', [
    ('company','attendance:write',3,4),
    ('dept','attendance:write',1,1),
    ('self','attendance:write',0,0),
    (None,'attendance:write',0,0),
    ('dept','attendance:read',1,1),
])
async def test_options_require_only_attendance_permission_and_respect_scope(sample,scope,permission,departments,positions):
    s=sample
    hidden=Department(code=s.prefix+'-hidden',name='停用部门',status='disabled');s.db.add(hidden);await s.db.flush()
    rows=[Position(code=s.prefix+'-pa',name='甲部岗位',department_id=s.departments[0].id),
          Position(code=s.prefix+'-pb',name='乙部岗位',department_id=s.departments[1].id),
          Position(code=s.prefix+'-pc',name='子部岗位',department_id=s.child.id),
          Position(code=s.prefix+'-pg',name='公司通用岗位'),
          Position(code=s.prefix+'-off',name='停用岗位',department_id=s.departments[0].id,status='disabled'),
          Position(code=s.prefix+'-hidden-p',name='停用部门的岗位',department_id=hidden.id)]
    s.db.add_all(rows);await s.db.flush()
    s.set_scope(scope,permissions=frozenset({permission}))
    before=await fingerprint(s.db)
    r=await s.client.get('/api/v1/attendance/settings/selector-options');assert r.status_code==200,r.text
    data=r.json();assert set(data)=={'departments','positions'}
    assert len(data['departments'])==departments and len(data['positions'])==positions
    assert all(set(x)=={'id','name'} for group in data.values() for x in group)
    assert hidden.id not in {x['id'] for x in data['departments']}
    if scope=='dept':
        assert {x['id'] for x in data['departments']}=={s.departments[0].id}
        assert {x['id'] for x in data['positions']}=={rows[0].id}
    assert (await s.client.get('/api/v1/departments')).status_code==403
    assert (await s.client.get('/api/v1/hr/positions')).status_code==403
    assert await fingerprint(s.db)==before


@pytest.mark.asyncio
@pytest.mark.parametrize('permission',['portal:access','training:read'])
async def test_unrelated_permission_cannot_read_attendance_selection_options(sample,permission):
    s=sample;s.set_scope('company',permissions=frozenset({permission}))
    before=await fingerprint(s.db)
    assert (await s.client.get('/api/v1/attendance/settings/selector-options')).status_code==403
    assert await fingerprint(s.db)==before
