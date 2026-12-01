"""在服务器的新建合成数据库中核对假别设置升级，保留原额度和已设期限。"""
import asyncio
import hashlib
import json
import subprocess

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from app.core.config import get_settings


async def run():
    url = make_url(get_settings().DATABASE_URL)
    assert (url.host, url.database, url.username) == ('isolated-db', 'isolated', 'isolated')
    engine = create_async_engine(url)
    try:
        async with engine.begin() as db:
            assert await db.scalar(text('select version_num from alembic_version')) == '0070_payroll_insurance_basis'
            await db.execute(text("""insert into leave_type(key,name,unit,special_kind,expiry_months)
                values ('comp_expiry_before','合成旧调休','day','compensatory',36)"""))
            eid = await db.scalar(text("""insert into employee(employee_no,name,status)
                values ('EXPIRY-SAMPLE','合成核对人员','active') returning id"""))
            await db.execute(text("""insert into leave_quota(employee_id,leave_type,year,granted_days,used_days,reserved_days)
                values (:eid,'comp_expiry_before',2026,2,.5,.25)"""), {'eid':eid})
            def signature(records):
                return hashlib.sha256(json.dumps(list(records), ensure_ascii=False).encode()).hexdigest()
            query = 'select to_jsonb(t)::text from leave_quota t order by id'
            prior_quotas = signature(await db.scalars(text(query)))
            old_fields = list(await db.scalars(text("""select column_name from information_schema.columns
                where table_schema='public' and table_name='leave_type' order by ordinal_position""")))
            cols = ','.join(db.dialect.identifier_preparer.quote(s) for s in old_fields)
            types_sql = 'select to_jsonb(t)::text from (select '+cols+' from leave_type order by id) t'
            prior_types = signature(await db.scalars(text(types_sql)))
        subprocess.run(['alembic','upgrade','0072_comp_expiry_policy'], check=True)
        async with engine.connect() as db:
            assert signature(await db.scalars(text(query))) == prior_quotas
            assert signature(await db.scalars(text(types_sql))) == prior_types
            assert await db.scalar(text('select count(*) from overtime_leave_credit')) == 0
            assert await db.scalar(text("""select count(*) from leave_type where comp_expiry_mode is not null
                or comp_expiry_month is not null or comp_expiry_anchor_year is not null or balance_unit is not null
                or balance_step is not null or allow_overdraft or overdraft_limit <> 0""")) == 0
            assert await db.scalar(text("select expiry_months from leave_type where key='comp_expiry_before'")) == 36
            print(json.dumps(dict(proof='COMP_EXPIRY_UPGRADE',status='PASS',
                from_revision='0070_payroll_insurance_basis',to_revision='0072_comp_expiry_policy',
                original_types_preserved=True,original_quotas_preserved=True,old_deadline_preserved=True,
                no_new_credit_events=True,new_settings_unused=True)))
    finally:
        await engine.dispose()


if __name__ == '__main__':
    asyncio.run(run())
