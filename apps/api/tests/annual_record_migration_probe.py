"""0052到0053隔离迁移，保留旧锁定工资；不代表正式副本升级。"""
import asyncio
import hashlib
import json
import sys
from sqlalchemy import text
from app.core.config import get_settings
from app.core.db import get_engine


async def snap(db,names,baseline=None):
    result={}
    for name in names:
        assert name.replace('_','').isalnum()
        fields=list((await db.execute(text("SELECT column_name FROM information_schema.columns WHERE table_schema='public' AND table_name=:name ORDER BY ordinal_position"),dict(name=name))).scalars())
        chosen=baseline[name]['fields'] if baseline else fields
        args=','.join("'%s',t.\"%s\""%(f,f) for f in chosen)
        rows=list((await db.execute(text('SELECT jsonb_build_object('+args+')::text FROM "'+name+'" t'))).scalars())
        result[name]=dict(fields=fields,count=len(rows),sha256=hashlib.sha256('\n'.join(sorted(rows)).encode()).hexdigest())
    return result


async def main(stage):
    assert stage in ['before','after']
    assert get_settings().DATABASE_URL.rsplit('/',1)[-1].startswith('isolated')
    engine=get_engine()
    async with engine.begin() as db:
        await db.execute(text("SET LOCAL TIME ZONE 'UTC'"))
        if stage=='before':
            assert await db.scalar(text('SELECT version_num FROM alembic_version'))=='0052_annual_payment_plans'
            await db.execute(text('CREATE TABLE annual_record_probe (payload jsonb NOT NULL)'))
            eid=await db.scalar(text("INSERT INTO employee(employee_no,name,status) VALUES('ANNUAL_RECORD_PROBE','合成旧工资保留','active') RETURNING id"))
            sid=await db.scalar(text("INSERT INTO salary_scheme(code,name,version,status,effective_from) VALUES('ANNUAL_RECORD_PROBE','合成方案','v1','published','2026-01-01') RETURNING id"))
            tid=await db.scalar(text("INSERT INTO payroll_task(period,scheme_id,status,rule_version,idempotency_key) VALUES('2026-11',:sid,'locked','v1','ANNUAL_RECORD_PROBE') RETURNING id"),dict(sid=sid))
            await db.execute(text("INSERT INTO payroll_detail(task_id,employee_id,period,status,gross_pay,si_employee,hf_employee,taxable_income,tax,other_deduction,net_pay) VALUES(:tid,:eid,'2026-11','locked',500,100,0,0,0,100,400)"),dict(tid=tid,eid=eid))
            names=list((await db.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename<>'annual_record_probe' ORDER BY tablename"))).scalars())
            before=await snap(db,names)
            await db.execute(text('INSERT INTO annual_record_probe(payload) VALUES(CAST(:v AS JSONB))'),dict(v=json.dumps(dict(eid=eid,sid=sid,tid=tid,tables=before))))
            print(json.dumps(dict(proof='ANNUAL_RECORD_MIGRATION_BEFORE',original_tables=len(before),locked_salary_fixture=True)))
        else:
            assert await db.scalar(text('SELECT version_num FROM alembic_version'))=='0053_annual_payroll_records'
            p=await db.scalar(text('SELECT payload FROM annual_record_probe'));before=p['tables'];after=await snap(db,before,before)
            for name in before:
                extra=set(after[name]['fields'])-set(before[name]['fields'])
                assert extra==({'annual_payroll_basis'} if name=='payroll_detail' else set())
                if name!='alembic_version':
                    assert after[name]['sha256']==before[name]['sha256'] and after[name]['count']==before[name]['count']
            names=set((await db.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename<>'annual_record_probe'"))).scalars())
            assert names-set(before)=={'payroll_annual_record'}
            assert await db.scalar(text('SELECT count(*) FROM payroll_annual_record'))==0
            assert await db.scalar(text('SELECT count(*) FROM payroll_detail WHERE annual_payroll_basis IS NOT NULL'))==0
            await db.execute(text('DELETE FROM payroll_detail WHERE task_id=:tid'),dict(tid=p['tid']))
            await db.execute(text('DELETE FROM payroll_task WHERE id=:tid'),dict(tid=p['tid']))
            await db.execute(text('DELETE FROM salary_scheme WHERE id=:sid'),dict(sid=p['sid']))
            await db.execute(text('DELETE FROM employee WHERE id=:eid'),dict(eid=p['eid']))
            await db.execute(text('DROP TABLE annual_record_probe'))
            print(json.dumps(dict(proof='ANNUAL_RECORD_MIGRATION_AFTER',status='PASS',original_tables=len(before),old_fields_and_records_preserved_except_migration_marker=True,old_locked_salary_unchanged=True,old_annual_basis_null=True,new_records_empty=True,synthetic_fixture_cleaned=True)))
    await engine.dispose()


if __name__=='__main__':asyncio.run(main(sys.argv[1]))
