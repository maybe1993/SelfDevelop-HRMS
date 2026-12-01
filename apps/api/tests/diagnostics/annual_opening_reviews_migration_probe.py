"""仅服务器独立0057副本：实际升0058并核对原表逐字段/记录；准备文件，不自动执行。"""
import asyncio
import hashlib
import json
import os
import subprocess
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import get_settings

OLD = '0057_legacy_payroll_sources'
NEW = '0058_annual_opening_reviews'
TABLE = 'payroll_annual_opening_review'


async def snapshot(engine):
    async with engine.connect() as db:
        tables = (await db.scalars(text("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename"))).all()
        quote = db.dialect.identifier_preparer.quote
        columns = (await db.execute(text(
            "SELECT table_name, column_name, data_type, udt_name, is_nullable, column_default, "
            "character_maximum_length, numeric_precision, numeric_scale "
            "FROM information_schema.columns WHERE table_schema='public' ORDER BY table_name, ordinal_position"
        ))).all()
        fields = {}
        for table_name, *definition in columns:
            fields.setdefault(table_name, []).append(definition)
        result = {}
        for table in tables:
            if table == 'alembic_version':
                continue
            raw = await db.scalar(text(f"SELECT COALESCE(jsonb_agg(to_jsonb(t) ORDER BY to_jsonb(t)::text)::text,'[]') FROM public.{quote(table)} t"))
            result[table] = dict(columns=fields[table], rows=len(json.loads(raw)), sha256=hashlib.sha256(raw.encode()).hexdigest())
        revision = await db.scalar(text('SELECT version_num FROM alembic_version'))
        return revision, result


async def check():
    settings = get_settings()
    url = make_url(settings.DATABASE_URL)
    # 本脚本不建立副本、不备份、不判断发布；必须由主负责人先准备完全独立的服务器副本。
    if not (url.database or '').startswith(('isolated', 'hs02_')) or os.environ.get('HRMS_OPENING_MIGRATION_COPY') != '0057-to-0058':
        raise RuntimeError('仅允许明确准备的服务器隔离副本，原正式和Safari库不运行本脚本')
    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    try:
        revision, before = await snapshot(engine)
        if revision != OLD or TABLE in before:
            raise RuntimeError('升级前必须是0057且未建立核对表，不能把已升级库当作迁移验证')
        # 不输出原配置/凭据/原记录，迁移输出只在本进程内检查退出状态。
        run = subprocess.run(['alembic', 'upgrade', NEW],
            cwd=Path(__file__).resolve().parents[2], text=True, capture_output=True, check=False)
        if run.returncode != 0:
            raise RuntimeError('隔离副本迁移未完成，请主负责人检查服务器原始记录')
        current, after = await snapshot(engine)
        if current != NEW or {key: value for key, value in after.items() if key != TABLE} != before or after.get(TABLE, {}).get('rows') != 0:
            raise RuntimeError('迁移前后原表记录或新表空状态不一致')
        async with engine.connect() as db:
            constraints = set((await db.scalars(text("SELECT conname FROM pg_constraint WHERE conrelid IN ('payroll_annual_plan'::regclass,'payroll_annual_opening_review'::regclass)"))).all())
        needed = {'uq_annual_plan_employee_year_id', 'fk_annual_opening_review_plan_owner',
                  'fk_annual_opening_review_previous_owner', 'uq_annual_opening_review_request',
                  'uq_annual_opening_review_version', 'uq_annual_opening_review_successor'}
        if not needed <= constraints:
            raise RuntimeError('新表关联和防重复约束未建立完整')
        return dict(status='PASS', old_revision=OLD, new_revision=NEW,
            original_tables=len(before), original_rows=sum(value['rows'] for value in before.values()),
            original_all_fields_and_rows_preserved=True, new_review_table_empty=True,
            required_constraints_present=True, formal_and_safari_not_targeted=True)
    finally:
        await engine.dispose()


if __name__ == '__main__':
    print(json.dumps(asyncio.run(check()), ensure_ascii=False, sort_keys=True))
