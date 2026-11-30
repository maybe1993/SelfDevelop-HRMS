"""仅在隔离服务器经正常接口新增年度核定专用员工和计划。"""
import asyncio,json,hashlib
from decimal import Decimal
from collections import Counter
from pathlib import Path
from httpx import AsyncClient
from sqlalchemy import text
from app.core.db import get_engine
from app.core.config import get_settings


async def snap():
    engine=get_engine();result={}
    async with engine.connect() as db:
        await db.execute(text('SET TRANSACTION READ ONLY'));await db.execute(text("SET LOCAL TIME ZONE 'UTC'"))
        names=list((await db.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename"))).scalars())
        for name in names:
            assert name.replace('_','').isalnum()
            rows=list((await db.execute(text(f'SELECT to_jsonb(t) FROM "{name}" t'))).scalars())
            fields=BASELINE[name]['fields']
            hashes=Counter(hashlib.sha256(json.dumps({k:r[k] for k in fields},sort_keys=True,default=str,separators=(',',':')).encode()).hexdigest() for r in rows)
            result[name]=dict(fields=fields,count=len(rows),row_fingerprints=dict(hashes))
    return result


async def main():
    assert get_settings().DATABASE_URL.rsplit('/',1)[-1]=='mk_select_demo'
    directory=Path('/tmp/balance-native-fixture-initial');directory.mkdir(mode=0o700)
    assert not (directory/'fixture.private.json').exists()
    before=await snap();assert set(before)==set(BASELINE) and len(before)==109
    assert all(not (Counter(BASELINE[n]['row_fingerprints'])-Counter(before[n]['row_fingerprints'])) for n in before)
    fixture=dict(code='BAL1130',name='合成年度核定员工',phase='starting')
    def save(): (directory/'fixture.private.json').write_text(json.dumps(fixture,ensure_ascii=False,indent=2)+'\n')
    save()
    base='http://api:8000'
    async with AsyncClient(base_url=base,headers={'Origin':base},timeout=60) as c:
        r=await c.post('/api/v1/auth/login',json=dict(username='setup_admin',password=ADMIN_PASSWORD));assert r.status_code==200
        c.headers['X-CSRF-Token']=c.cookies['csrf_token']
        try:
            r=await c.get('/api/v1/employees',params=dict(keyword=fixture['code'],page_size=200));assert r.status_code==200
            assert not any(e['employee_no']==fixture['code'] for e in r.json()['items']), '专用工号已存在，本次未覆盖'
            r=await c.post('/api/v1/hr/employees',json=dict(employee_no=fixture['code'],name=fixture['name'],hire_date='2026-11-01'))
            assert r.status_code==201;fixture['employee_id']=r.json()['id'];fixture['phase']='employee_created';save()
            eid=fixture['employee_id'];path=f'/api/v1/hr/employees/{eid}/salary-profiles'
            r=await c.get(path);assert r.status_code==200 and r.json()['items']==[]
            r=await c.put(f'/api/v1/hr/employees/{eid}/salary-profile',json=dict(expected_configuration_token=r.json()['configuration_token'],
                effective_from='2026-11-01',monthly_salary=None,annual_salary='120000.00',annual_payout_mode='quarterly',monthly_payout_ratio='0'))
            assert r.status_code==200;fixture['phase']='salary_created';save()
            plans=f'/api/v1/hr/employees/{eid}/annual-payment-plans?year=2026'
            r=await c.get(plans);assert r.status_code==200 and r.json()['items']==[]
            r=await c.post(plans,json=dict(expected_configuration_token=r.json()['configuration_token'],month_ratios=[dict(month=12,ratio='1')],
                reason='仅用于隔离年度工资核定实操，保留原员工资料',opening_balance=None))
            assert r.status_code==201;fixture['plan_id']=r.json()['id'];fixture['phase']='plan_created';save()
            r=await c.get(path);assert r.status_code==200 and len(r.json()['items'])==1
            profile=r.json()['items'][0];assert profile['annual_payout_mode']=='quarterly' and profile['monthly_salary'] is None and Decimal(str(profile['monthly_payout_ratio']))==0
            r=await c.get(plans);assert r.status_code==200 and len(r.json()['items'])==1 and not r.json()['items'][0]['salary_source_changed']
            fixture['phase']='ready_for_profile_and_plan_native_check';save()
        finally:
            await c.post('/api/v1/auth/logout',json={})
    after=await snap();assert set(after)==set(before)
    assert all(not (Counter(before[n]['row_fingerprints'])-Counter(after[n]['row_fingerprints'])) for n in before)
    (directory/'after-row-fingerprints.json').write_text(json.dumps(after,indent=2)+'\n')
    report=dict(status='PASS',scope='SYNTHETIC_NORMAL_HTTP_EMPLOYEE_SALARY_PLAN_PREPARATION_ONLY',tables_checked=109,
        original_rows_preserved=True,login_derived_timestamps_excluded=True,new_employee=1,new_salary_profile=1,new_annual_plan=1,
        original_accounts_roles_and_passwords_unchanged=True,zero_ratio_readback=True,formal_not_changed=True,
        not_native_acceptance=True,attendance_insurance_tax_and_payroll_not_prepared_yet=True)
    (directory/'verification.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report))
    await get_engine().dispose()


asyncio.run(main())
