"""服务器隔离库的0051到0052核对；正式副本升级另验。"""
import asyncio
import hashlib
import json
import sys
from sqlalchemy import text
from app.core.config import get_settings
from app.core.db import get_engine


async def snapshot(db, names):
    result={}
    for name in names:
        assert name.replace('_','').isalnum()
        fields=(await db.execute(text("SELECT column_name FROM information_schema.columns WHERE table_schema='public' AND table_name=:name ORDER BY ordinal_position"),dict(name=name))).scalars().all()
        records=(await db.execute(text('SELECT row_to_json(t)::text FROM "'+name+'" t'))).scalars().all()
        result[name]=dict(fields=list(fields),count=len(records),sha256=hashlib.sha256('\n'.join(sorted(records)).encode()).hexdigest())
    return result


async def main(stage):
    assert stage in ['before','after']
    assert get_settings().DATABASE_URL.rsplit('/',1)[-1].startswith('isolated')
    engine=get_engine()
    async with engine.begin() as db:
        await db.execute(text("SET LOCAL TIME ZONE 'UTC'"))
        if stage=='before':
            assert await db.scalar(text('SELECT version_num FROM alembic_version'))=='0051_role_field_visibility'
            await db.execute(text('CREATE TABLE annual_migration_probe (payload jsonb NOT NULL)'))
            eid=await db.scalar(text("INSERT INTO employee(employee_no,name,status) VALUES('ANNUAL_MIGRATION_ONLY','合成年度迁移核对','active') RETURNING id"))
            for amount,ratio in [(0,0),(120000,1)]:
                await db.execute(text("INSERT INTO salary_profile(employee_id,effective_from,annual_salary,monthly_payout_ratio) VALUES(:eid,'2026-01-01',:amount,:ratio)"),dict(eid=eid,amount=amount,ratio=ratio))
            names=(await db.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename<>'annual_migration_probe' ORDER BY tablename"))).scalars().all()
            before=await snapshot(db,names)
            await db.execute(text('INSERT INTO annual_migration_probe(payload) VALUES(CAST(:value AS JSONB))'),dict(value=json.dumps(dict(employee_id=eid,tables=before))))
            print(json.dumps(dict(proof='ANNUAL_MIGRATION_BEFORE',original_tables=len(before),salary_fixture_rows=2)))
        else:
            assert await db.scalar(text('SELECT version_num FROM alembic_version'))=='0052_annual_payment_plans'
            payload=await db.scalar(text('SELECT payload FROM annual_migration_probe'))
            original=payload['tables'];after=await snapshot(db,original)
            assert all(after[n]==original[n] for n in original if n!='alembic_version')
            names=set((await db.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename<>'annual_migration_probe'"))).scalars())
            assert names-set(original)=={'payroll_annual_plan'}
            assert await db.scalar(text('SELECT count(*) FROM payroll_annual_plan'))==0
            await db.execute(text('DELETE FROM salary_profile WHERE employee_id=:eid'),dict(eid=payload['employee_id']))
            await db.execute(text('DELETE FROM employee WHERE id=:eid'),dict(eid=payload['employee_id']))
            await db.execute(text('DROP TABLE annual_migration_probe'))
            print(json.dumps(dict(proof='ANNUAL_MIGRATION_AFTER',status='PASS',original_tables=len(original),original_tables_fields_and_rows_preserved_except_migration_marker=True,new_plan_table_empty=True,synthetic_rows_cleaned=True)))
    await engine.dispose()


if __name__=='__main__':asyncio.run(main(sys.argv[1]))
