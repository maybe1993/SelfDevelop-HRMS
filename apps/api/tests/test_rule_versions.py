"""不可变核对版本、范围冲突与权限；不接日报/工资执行。"""
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
import asyncio,json,secrets
import pytest
from sqlalchemy import select,delete
from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker
from app.core.config import get_settings
from app.models.attendance import OvertimeRule
from app.models.rule_version import AttendanceRuleVersion
from app.models.system import Department
from app.services.rule_versions import digest,scope,select_version,save_version,snapshot
from tests.test_hs01_scope import sample

DAY=date(2026,11,1)

def ver(i,kind='employee',ids=(7,),**kw):
    value={'scope_type':kind,'scope_values':json.dumps(list(ids)),'rule_type':'workday','name':'测试','code':'unit'}
    row=SimpleNamespace(id=i,source_id=i,version=1,effective_from=DAY,effective_to=DAY+timedelta(days=5),snapshot=value,digest=digest(value))
    for k,v in kw.items():setattr(row,k,v)
    return row


def choose(rows,**kw):
    return select_version(rows,employee_id=7,department_id=3,position_id=4,work_date=kw.get('day',DAY),rule_type=kw.get('kind','workday'))


@pytest.mark.parametrize('bad',[None,'[]',[],[True],[0],[-1],['7'],[7,7],'bad'])
def test_empty_or_bad_scope_never_expands_to_all(bad):
    with pytest.raises(ValueError):scope({'scope_type':'employee','scope_values':bad,'rule_type':'workday'})


def test_priority_boundaries_and_no_default():
    a,b,c=ver(1,'department',(3,)),ver(2,'position',(4,)),ver(3)
    assert choose([a,b,c]) is c
    assert choose([a,b]) is b
    assert choose([a]) is a
    assert choose([c],day=DAY-timedelta(days=1)) is None
    assert choose([c],day=DAY+timedelta(days=5)) is c
    assert choose([c],day=DAY+timedelta(days=6)) is None
    assert choose([c],kind='holiday') is None
    assert choose([ver(4,'department',(99,))]) is None


def test_tie_or_corruption_never_uses_smallest_id_or_fallback():
    with pytest.raises(ValueError):choose([ver(1),ver(2)])
    with pytest.raises(ValueError):choose([ver(1,'department',(3,)),ver(2,'department',(3,)),ver(3)])
    with pytest.raises(ValueError):choose([ver(1),ver(2,digest='bad')])
    with pytest.raises(ValueError):choose([ver(1,'unknown')])


async def create(s,code,kind,ids):
    r=OvertimeRule(code=code,name='隔离核对版本',rule_type='workday',scope_type=kind,scope_values=json.dumps(ids),status='active',ratio=Decimal('1.500'))
    s.db.add(r);await s.db.commit();await s.db.refresh(r)
    return r


async def publish(s,row,start=DAY,end=DAY+timedelta(days=5),token=None):
    return await s.client.post('/api/v1/attendance/rule-versions',json={'source_id':row.id,'expected_digest':token or digest(snapshot(row)),'effective_from':str(start),'effective_to':str(end)})


@pytest.mark.asyncio
async def test_versions_are_frozen_and_date_specific(sample):
    s=sample;s.set_scope('company',permissions=frozenset({'attendance:overtime_rule_manage'}))
    row=await create(s,s.prefix.lower(),'employee',[s.people[0].id])
    r=await publish(s,row);assert r.status_code==201,r.text
    first=r.json();assert first['version']==1 and first['consumer_state']=='preview_only'
    row.ratio=Decimal('2.000');row.name='后来修改';row.status='disabled';await s.db.commit()
    async def preview(day):return await s.client.post('/api/v1/attendance/rule-versions/preview',json={'employee_id':s.people[0].id,'work_date':str(day),'rule_type':'workday'})
    r=await preview(DAY);assert r.status_code==200 and r.json()['selected']['name']=='隔离核对版本',r.text
    saved=await s.db.get(AttendanceRuleVersion,first['id']);assert saved.snapshot['ratio']=='1.500'
    assert (await preview(DAY-timedelta(days=1))).json()['selected'] is None
    row.status='active';await s.db.commit()
    assert (await publish(s,row)).status_code==404
    r=await publish(s,row,DAY+timedelta(days=6),DAY+timedelta(days=10));assert r.status_code==201 and r.json()['version']==2,r.text
    assert (await preview(DAY+timedelta(days=6))).json()['selected']['name']=='后来修改'
    # 没有版本修改/删除接口。
    assert (await s.client.delete('/api/v1/attendance/rule-versions/'+str(first['id']))).status_code in (404,405)


@pytest.mark.asyncio
async def test_publish_rejects_empty_conflict_stale_and_missing_refs(sample):
    s=sample;s.set_scope('company',permissions=frozenset({'attendance:overtime_rule_manage'}))
    row=await create(s,s.prefix.lower(),'department',[])
    assert (await publish(s,row)).status_code==404
    row.scope_values=json.dumps([s.departments[0].id]);await s.db.commit()
    old=digest(snapshot(row));row.name='变动后';await s.db.commit()
    assert (await publish(s,row,token=old)).status_code==404
    assert (await publish(s,row,end=DAY-timedelta(days=1))).status_code==404
    assert (await publish(s,row)).status_code==201
    other=await create(s,s.prefix.lower()+'b','department',[s.departments[0].id])
    r=await publish(s,other);assert r.status_code==404 and '同级' in r.text,r.text
    other.scope_type='employee';other.scope_values=json.dumps([s.people[0].id]);await s.db.commit()
    assert (await publish(s,other)).status_code==201
    other.scope_values=json.dumps([99999999]);await s.db.commit()
    assert (await publish(s,other,start=DAY+timedelta(days=6),end=DAY+timedelta(days=10))).status_code==404


@pytest.mark.asyncio
async def test_permission_boundaries_and_missing_reference_no_fallback(sample):
    s=sample;perms=frozenset({'attendance:overtime_rule_manage'})
    s.set_scope('company',permissions=perms)
    row=await create(s,s.prefix.lower(),'employee',[s.people[0].id])
    assert (await publish(s,row)).status_code==201
    for scope_name,permissions,expected in [('self',perms,404),('company',frozenset({'portal:access'}),403),('company',perms,200)]:
        s.set_scope(scope_name,permissions=permissions)
        assert (await s.client.get('/api/v1/attendance/rule-versions')).status_code==expected
        p=await s.client.post('/api/v1/attendance/rule-versions/preview',json={'employee_id':s.people[0].id,'work_date':str(DAY),'rule_type':'workday'})
        assert p.status_code==expected,p.text
        if expected!=200:assert (await publish(s,row)).status_code==expected
    s.people[0].status='disabled';await s.db.commit()
    r=await s.client.post('/api/v1/attendance/rule-versions/preview',json={'employee_id':s.people[1].id,'work_date':str(DAY),'rule_type':'workday'})
    assert r.status_code==404 and '停用' in r.text,r.text


@pytest.mark.asyncio
async def test_concurrent_same_level_publication_only_one_commits():
    url=get_settings().DATABASE_URL;assert '/isolated' in url or '/hs01_' in url
    engine=create_async_engine(url);maker=async_sessionmaker(engine,expire_on_commit=False)
    key='version-'+secrets.token_hex(6);ids=[];deptid=None
    try:
        async with maker() as db:
            d=Department(code=key,name='并发隔离部门',status='active',level=1);db.add(d);await db.flush();deptid=d.id
            for i in range(2):
                r=OvertimeRule(code=key+str(i),name='并发核对',rule_type='workday',scope_type='department',scope_values=json.dumps([deptid]),status='active')
                db.add(r);await db.flush();ids.append(r.id)
            await db.commit()
        async def publish_one(i):
            async with maker() as db:
                r=await db.get(OvertimeRule,i)
                try:
                    await save_version(db,source_id=i,expected_digest=digest(snapshot(r)),start=DAY,end=DAY,user_id=1)
                    await db.commit();return 'saved'
                except ValueError:
                    await db.rollback();return 'conflict'
        assert sorted(await asyncio.wait_for(asyncio.gather(*(publish_one(i) for i in ids)),timeout=20))==['conflict','saved']
    finally:
        async with maker() as db:
            await db.execute(delete(AttendanceRuleVersion).where(AttendanceRuleVersion.source_id.in_(ids)))
            await db.execute(delete(OvertimeRule).where(OvertimeRule.id.in_(ids)))
            if deptid:await db.execute(delete(Department).where(Department.id==deptid))
            await db.commit()
        await engine.dispose()

@pytest.mark.asyncio
async def test_source_planned_date_can_save_clear_and_limits_version_start(sample):
    s=sample;s.set_scope('company',permissions=frozenset({'attendance:overtime_rule_manage'}))
    body={'code':'plan_'+secrets.token_hex(5),'name':'隔离计划日期','rule_type':'workday','scope_type':'employee','scope_values':[s.people[0].id],'effective_date':str(date.today()+timedelta(days=2))}
    r=await s.client.post('/api/v1/attendance/overtime-rules',json=body);assert r.status_code==201,r.text
    row=await s.db.get(OvertimeRule,r.json()['id'])
    assert (await publish(s,row,start=date.today(),end=date.today()+timedelta(days=3))).status_code==404
    body['effective_date']=None
    r=await s.client.put('/api/v1/attendance/overtime-rules/'+str(row.id),json=body);assert r.status_code==200,r.text
    await s.db.refresh(row);assert row.effective_date is None
    assert (await publish(s,row,start=date.today(),end=date.today()+timedelta(days=3))).status_code==201


@pytest.mark.asyncio
async def test_old_combined_compensation_must_be_changed_before_reuse(sample):
    s = sample
    s.set_scope('company', permissions=frozenset({'attendance:overtime_rule_manage', 'attendance:read'}))
    employee_id = s.people[0].id
    rule = await create(s, s.prefix.lower().replace('-', '_'), 'employee', [employee_id])
    rule.pay_mode = 'both'
    rule.status = 'disabled'
    await s.db.commit()
    path = '/api/v1/attendance/overtime-rules'
    listed = await s.client.get(path)
    assert listed.status_code == 200
    assert next(r for r in listed.json() if r['id'] == rule.id)['pay_mode'] == 'both'

    body = dict(code=rule.code, name=rule.name, rule_type='workday', scope_type='employee',
                scope_values=[employee_id], pay_mode='both')
    for response in (await s.client.post(path, json=body),
                     await s.client.put(f'{path}/{rule.id}', json=body)):
        assert response.status_code == 422
        assert '只能选择一种' in response.text
    enable = await s.client.post(f'{path}/{rule.id}/enable')
    assert enable.status_code == 404 and '只能选择一种' in enable.text
    await s.db.refresh(rule)
    assert rule.status == 'disabled' and rule.pay_mode == 'both'

    # 历史上已经处于启用状态的旧设置，也须先改选一种再另存。
    rule.status = 'active'
    await s.db.commit()
    rejected = await publish(s, rule)
    assert rejected.status_code == 404 and '只能选择一种' in rejected.text
    body['pay_mode'] = 'ot_pay'
    saved = await s.client.put(f'{path}/{rule.id}', json=body)
    assert saved.status_code == 200, saved.text
    await s.db.refresh(rule)
    version = await publish(s, rule)
    assert version.status_code == 201, version.text
    assert version.json()['pay_mode'] == 'ot_pay'
