"""0053到0054保留旧计划及原核对凭据；仅隔离库。"""
import asyncio
import json
import sys
from sqlalchemy import text,select
from app.core.db import get_engine
from app.core.config import get_settings
from app.models.annual_payment import AnnualPaymentPlan
from app.api.annual_payments import _signed,_verify
from tests.annual_record_migration_probe import snap


async def main(stage):
    assert stage in ['before','after']
    assert get_settings().DATABASE_URL.rsplit('/',1)[-1].startswith('isolated')
    engine=get_engine()
    async with engine.begin() as db:
        await db.execute(text("SET LOCAL TIME ZONE 'UTC'"))
        if stage=='before':
            assert await db.scalar(text('SELECT version_num FROM alembic_version'))=='0053_annual_payroll_records'
            await db.execute(text('CREATE TABLE annual_opening_probe(payload jsonb NOT NULL)'))
            eid=await db.scalar(text("INSERT INTO employee(employee_no,name,status) VALUES('ANNUAL_OPENING_PROBE','合成旧年度计划','active') RETURNING id"))
            uid=await db.scalar(text("INSERT INTO app_user(username,password_hash,must_change_password) VALUES('ANNUAL_OPENING_PROBE','synthetic-nonlogin',false) RETURNING id"))
            values=dict(employee_id=eid,year=2026,version=1,month_ratios=[dict(month=12,ratio='1')],salary_profiles=[],reason='合成旧计划保留',created_by=uid)
            pid=await db.scalar(text("INSERT INTO payroll_annual_plan(employee_id,year,version,month_ratios,salary_profiles,reason,created_by,digest) VALUES(:eid,2026,1,CAST(:months AS JSON),'[]',:reason,:uid,:digest) RETURNING id"),dict(eid=eid,uid=uid,months=json.dumps(values['month_ratios']),reason=values['reason'],digest=_signed(values)))
            names=list((await db.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename<>'annual_opening_probe' ORDER BY tablename"))).scalars())
            before=await snap(db,names)
            await db.execute(text('INSERT INTO annual_opening_probe(payload) VALUES(CAST(:value AS JSONB))'),dict(value=json.dumps(dict(eid=eid,uid=uid,pid=pid,tables=before))))
            print(json.dumps(dict(proof='ANNUAL_OPENING_MIGRATION_BEFORE',original_tables=len(before),old_plan_fixture=True)))
        else:
            assert await db.scalar(text('SELECT version_num FROM alembic_version'))=='0054_annual_opening_balance'
            p=await db.scalar(text('SELECT payload FROM annual_opening_probe'));before=p['tables'];after=await snap(db,before,before)
            for n in before:
                assert set(after[n]['fields'])-set(before[n]['fields'])==({'opening_balance'} if n=='payroll_annual_plan' else set())
                if n!='alembic_version':assert (after[n]['count'],after[n]['sha256'])==(before[n]['count'],before[n]['sha256'])
            assert await db.scalar(text('SELECT count(*) FROM payroll_annual_plan WHERE opening_balance IS NOT NULL'))==0
            # 复用同一连接，读取新列并核对旧凭据，不补造接续余额。
            from types import SimpleNamespace
            values=(await db.execute(text('SELECT * FROM payroll_annual_plan WHERE id=:id'),dict(id=p['pid']))).mappings().one()
            row=SimpleNamespace(**values);_verify([row]);assert row.opening_balance is None
            await db.execute(text('DELETE FROM payroll_annual_plan WHERE id=:id'),dict(id=p['pid']))
            await db.execute(text('DELETE FROM app_user WHERE id=:id'),dict(id=p['uid']))
            await db.execute(text('DELETE FROM employee WHERE id=:id'),dict(id=p['eid']))
            await db.execute(text('DROP TABLE annual_opening_probe'))
            print(json.dumps(dict(proof='ANNUAL_OPENING_MIGRATION_AFTER',status='PASS',original_tables=len(before),old_fields_and_rows_preserved_except_marker=True,old_plan_signature_valid=True,opening_still_null=True,synthetic_fixture_cleaned=True)))
    await engine.dispose()


if __name__=='__main__':asyncio.run(main(sys.argv[1]))
