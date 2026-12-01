"""0069 合成工资库升级前后对照。新建的独立合成库退出时整体清理。"""
import asyncio
import hashlib
import json
import os
import subprocess

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import get_settings


async def compare(db, exclude_basis):
    tables = list(await db.scalars(text(
        "SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename <> 'alembic_version' ORDER BY 1")))
    result = {}
    quote = db.dialect.identifier_preparer.quote
    for table in tables:
        expr = "(to_jsonb(t)-'insurance_basis')" if exclude_basis and table == 'payroll_detail' else 'to_jsonb(t)'
        raw = await db.scalar(text(f"SELECT coalesce(jsonb_agg({expr} ORDER BY {expr}::text)::text,'[]') FROM {quote(table)} t"))
        fields = (await db.execute(text("""SELECT column_name, data_type, udt_name, is_nullable, column_default,
            character_maximum_length, numeric_precision, numeric_scale FROM information_schema.columns
            WHERE table_schema='public' AND table_name=:name ORDER BY ordinal_position"""), dict(name=table))).all()
        if exclude_basis and table == 'payroll_detail':
            assert fields[-1][0:5] == ('insurance_basis', 'json', 'json', 'YES', None)
            fields = fields[:-1]
        result[table] = dict(count=len(json.loads(raw)), digest=hashlib.sha256(raw.encode()).hexdigest(), fields=fields)
    return result


async def main():
    url = make_url(get_settings().DATABASE_URL)
    assert url.host == 'isolated-db' and url.database == 'isolated' and url.username == 'isolated'
    assert os.environ['HRMS_INSURANCE_UPGRADE_PROBE'] == 'synthetic-0069-0070'
    engine = create_async_engine(url)
    try:
        async with engine.begin() as db:
            assert await db.scalar(text('SELECT version_num FROM alembic_version')) == '0069_insurance_monthly_changes'
            assert await db.scalar(text('SELECT count(*) FROM employee')) == 0
            eid = await db.scalar(text("INSERT INTO employee(employee_no,name) VALUES ('SYNTHETIC0070','合成核对') RETURNING id"))
            sid = await db.scalar(text("""INSERT INTO salary_scheme(code,name,version,status,effective_from)
                VALUES ('SYNTHETIC0070','合成工资','v1','published','2026-01-01') RETURNING id"""))
            for month, status, task_status in [('2026-10','locked','locked'), ('2026-11','draft','calculated')]:
                tid = await db.scalar(text("""INSERT INTO payroll_task(period,scheme_id,status,rule_version,idempotency_key)
                    VALUES (:month,:sid,:state,'v1',:month) RETURNING id"""), dict(month=month,sid=sid,state=task_status))
                did = await db.scalar(text("""INSERT INTO payroll_detail(task_id,employee_id,period,status,
                    gross_pay,si_employee,hf_employee,taxable_income,tax,other_deduction,net_pay,tax_snapshot)
                    VALUES (:tid,:eid,:month,:state,8000,480,100,7420,200,580,7220,json_build_object('synthetic',true)) RETURNING id"""),
                    dict(tid=tid,eid=eid,month=month,state=status))
                await db.execute(text("""INSERT INTO payroll_detail_item(detail_id,item_code,item_name,amount,item_type,formula_used)
                    VALUES (:did,'BASE','合成月薪',8000,'income','base_salary')"""), dict(did=did))
            await db.execute(text("""INSERT INTO tax_ledger(employee_id,tax_year,cumulative_income,cumulative_special_deduction,
                cumulative_special_additional,cumulative_other_deduction,cumulative_tax_paid,months_paid,tax_basis)
                VALUES (:eid,2026,8000,580,0,0,200,10,json_build_object('synthetic',true))"""),dict(eid=eid))
            before = await compare(db, False)
        subprocess.run(['alembic','upgrade','0070_payroll_insurance_basis'], check=True, capture_output=True)
        async with engine.connect() as db:
            assert await db.scalar(text('SELECT version_num FROM alembic_version')) == '0070_payroll_insurance_basis'
            assert await compare(db, True) == before
            assert await db.scalar(text('SELECT count(*) FROM payroll_detail WHERE insurance_basis IS NULL')) == 2
            print(json.dumps(dict(status='PASS', old_version='0069_insurance_monthly_changes',
                                  new_version='0070_payroll_insurance_basis', original_business_tables=len(before),
                                  original_business_rows=sum(item['count'] for item in before.values()),
                                  locked_and_draft_payroll_details=2, old_basis_is_null=True,
                                  original_columns_and_rows_equal=True, synthetic_tax_ledgers=1,
                                  synthetic_pay_lines=2)))
    finally:
        await engine.dispose()


if __name__ == '__main__':
    asyncio.run(main())
