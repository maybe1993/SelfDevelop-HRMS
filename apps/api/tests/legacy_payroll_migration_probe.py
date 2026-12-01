"""服务器隔离库0056到0057：只增加外部来源4表，不修改原记录。"""
import asyncio
import json
import sys
from sqlalchemy import text
from app.core.db import get_engine
from app.core.config import get_settings
from tests.annual_record_migration_probe import snap


NEW_TABLES = {'legacy_payroll_employee', 'legacy_payroll_employee_version',
    'legacy_payroll_wage', 'legacy_payroll_wage_version'}


async def main(stage):
    assert stage in ['before', 'after']
    assert get_settings().DATABASE_URL.rsplit('/', 1)[-1].startswith('isolated')
    engine = get_engine()
    async with engine.begin() as db:
        await db.execute(text("SET LOCAL TIME ZONE 'UTC'"))
        if stage == 'before':
            assert await db.scalar(text('SELECT version_num FROM alembic_version')) == '0056_annual_recovery'
            names = list((await db.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename"))).scalars())
            assert not NEW_TABLES.intersection(names)
            before = await snap(db, names)
            await db.execute(text('CREATE TABLE legacy_payroll_probe(payload jsonb NOT NULL)'))
            await db.execute(text('INSERT INTO legacy_payroll_probe(payload) VALUES(CAST(:value AS JSONB))'),
                {'value': json.dumps(before)})
            print(json.dumps(dict(proof='LEGACY_PAYROLL_MIGRATION_BEFORE', original_tables=len(names))))
        else:
            assert await db.scalar(text('SELECT version_num FROM alembic_version')) == '0057_legacy_payroll_sources'
            before = await db.scalar(text('SELECT payload FROM legacy_payroll_probe'))
            after = await snap(db, before, before)
            for name in before:
                assert after[name]['fields'] == before[name]['fields']
                if name != 'alembic_version':
                    assert (after[name]['count'], after[name]['sha256']) == (before[name]['count'], before[name]['sha256'])
            names = set((await db.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename<>'legacy_payroll_probe'"))).scalars())
            assert names - set(before) == NEW_TABLES
            for name in sorted(NEW_TABLES):
                assert await db.scalar(text('SELECT count(*) FROM "' + name + '"')) == 0
            await db.execute(text('DROP TABLE legacy_payroll_probe'))
            print(json.dumps(dict(proof='LEGACY_PAYROLL_MIGRATION_AFTER', status='PASS',
                original_tables=len(before), old_fields_and_rows_preserved_except_marker=True,
                new_tables=4, new_tables_empty=True, probe_cleaned=True)))
    await engine.dispose()


if __name__ == '__main__':
    asyncio.run(main(sys.argv[1]))
