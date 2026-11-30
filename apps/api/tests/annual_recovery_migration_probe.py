"""仅在服务器隔离库核对0055到0056，原资料不变且新表为空。"""
import asyncio,json,sys
from sqlalchemy import text
from app.core.db import get_engine
from app.core.config import get_settings
from tests.annual_record_migration_probe import snap


async def main(stage):
    assert stage in ['before','after']
    assert get_settings().DATABASE_URL.rsplit('/',1)[-1].startswith('isolated')
    engine=get_engine()
    async with engine.begin() as db:
        if stage=='before':
            assert await db.scalar(text('SELECT version_num FROM alembic_version'))=='0055_annual_balance_events'
            names=list((await db.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename"))).scalars())
            before=await snap(db,names)
            await db.execute(text('CREATE TABLE annual_recovery_probe(payload jsonb NOT NULL)'))
            await db.execute(text('INSERT INTO annual_recovery_probe(payload) VALUES(CAST(:value AS JSONB))'),dict(value=json.dumps(before)))
            print(json.dumps(dict(proof='ANNUAL_RECOVERY_MIGRATION_BEFORE',original_tables=len(names))))
        else:
            assert await db.scalar(text('SELECT version_num FROM alembic_version'))=='0056_annual_recovery'
            before=await db.scalar(text('SELECT payload FROM annual_recovery_probe'));after=await snap(db,before,before)
            for name in before:
                assert after[name]['fields']==before[name]['fields']
                if name!='alembic_version':assert (after[name]['count'],after[name]['sha256'])==(before[name]['count'],before[name]['sha256'])
            assert await db.scalar(text('SELECT count(*) FROM payroll_annual_recovery'))==0
            assert await db.scalar(text('SELECT count(*) FROM payroll_annual_recovery_event'))==0
            await db.execute(text('DROP TABLE annual_recovery_probe'))
            print(json.dumps(dict(proof='ANNUAL_RECOVERY_MIGRATION_AFTER',status='PASS',original_tables=len(before),
                old_fields_and_rows_preserved_except_marker=True,new_events_empty=True)))
    await engine.dispose()


if __name__=='__main__':asyncio.run(main(sys.argv[1]))
