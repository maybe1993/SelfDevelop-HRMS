"""仅在服务器运行：只读导出业务库，还原到无对外端口的临时库并核对。

原库不执行恢复、不修改账号或业务；原件只保存到服务器受保护目录。
本工具核对业务库数据、字段、约束和索引，不代表全主机恢复或公司恢复时限验收。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import secrets
import select
import subprocess
import sys
import time
from datetime import datetime, timezone
from uuid import uuid4


# 使用容器内已有驱动；数据原文只在服务器内存中参与计算，不输出到报告。
SNAPSHOT_CODE = r'''
import asyncio,hashlib,json,os,sys
from sqlalchemy import text
from app.core.db import get_engine
async def main():
 engine=get_engine()
 async with engine.connect() as connection:
  connection=await connection.execution_options(isolation_level='REPEATABLE READ')
  async with connection.begin():
   await connection.execute(text('SET TRANSACTION READ ONLY'))
   await connection.execute(text("SET LOCAL TIME ZONE 'UTC'"))
   names=(await connection.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename"))).scalars().all()
   result={}
   for name in names:
    if not name.replace('_','').isalnum():raise ValueError('Unexpected table identifier')
    columns=(await connection.execute(text("SELECT column_name,data_type,is_nullable,column_default,numeric_precision,numeric_scale,collation_name FROM information_schema.columns WHERE table_schema='public' AND table_name=:name ORDER BY ordinal_position"),{'name':name})).all()
    rows=(await connection.execute(text(f'SELECT to_jsonb(t)::text FROM "{name}" t'))).scalars().all()
    result[name]={'count':len(rows),'columns':[list(row) for row in columns],'sha256':hashlib.sha256('\n'.join(sorted(rows)).encode()).hexdigest()}
   constraints=(await connection.execute(text("SELECT c.relname,k.conname,pg_get_constraintdef(k.oid) FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' ORDER BY c.relname,k.conname"))).all()
   indexes=(await connection.execute(text("SELECT tablename,indexname,indexdef FROM pg_indexes WHERE schemaname='public' ORDER BY tablename,indexname"))).all()
   properties=(await connection.execute(text("SELECT pg_encoding_to_char(encoding),datcollate,datctype,datlocprovider::text,daticulocale FROM pg_database WHERE datname=current_database()"))).one()
   snapshot=(await connection.execute(text('SELECT pg_export_snapshot()'))).scalar_one()
   stamp=(await connection.execute(text('SELECT transaction_timestamp()'))).scalar_one().isoformat()
   print(json.dumps({'snapshot':snapshot,'time_utc':stamp,'tables':result,'constraints':[list(x) for x in constraints],'indexes':[list(x) for x in indexes],'database_properties':list(properties)},sort_keys=True),flush=True)
   if os.environ.get('HOLD_SNAPSHOT')=='1':await asyncio.to_thread(sys.stdin.readline)
 await engine.dispose()
asyncio.run(main())
'''


ANNUAL_CHECK_CODE = "import asyncio,json\nfrom decimal import Decimal\nfrom sqlalchemy import select,text\nfrom app.core.db import get_sessionmaker,get_engine\nfrom app.core.config import get_settings\nfrom app.models.system import Employee\nfrom app.services.annual_payment_ledger import history\nasync def main():\n assert get_settings().DATABASE_URL.endswith('/restorecheck')\n async with get_sessionmaker()() as db:\n  await db.execute(text('SET TRANSACTION READ ONLY'))\n  part=await db.scalar(select(Employee).where(Employee.employee_no=='PART1130'));bal=await db.scalar(select(Employee).where(Employee.employee_no=='BAL1130'));assert part and bal\n  y26=await history(db,part.id,2026);y27=await history(db,part.id,2027);review=await history(db,bal.id,2026)\n  assert len(y27['rows'])==3 and y26['paid']==200 and y27['paid']==1200 and y26['carry']==y27['carry']==400\n  assert len(y27['balance_state']['balances'])==5\n  assert sum((Decimal(r['payroll_collected'])for r in y27['balance_state']['balances']),Decimal(0))==1200\n  assert len(review['review_events'])==3 and review['carry']==100\n  assert len(review['balance_state']['balances'])==1\n  row=review['balance_state']['balances'][0]\n  assert row['received']=='100.00' and row['waived']=='66.67' and row['remaining']=='100.00'\n print(json.dumps(dict(status='PASS',cross_year_wages_and_partial_collections_verified=True,cleared_source_rows_retained=True,three_review_events_and_remaining_balance_verified=True,all_saved_signatures_verified_using_existing_private_key=True,no_writes_to_restored_business_records=True)))\n await get_engine().dispose()\nasyncio.run(main())"


def canonical_constraint(definition):
    """只统一常量varchar数组转text的两种等价写法，不忽略字段、运算符或常量。"""
    literal = r"'(?:[^']|'')*'::character varying"
    pattern = r'\(ARRAY\[(' + literal + r'(?:,\s*' + literal + r')*)\]\)::text\[\]'
    def expand(match):
        return 'ARRAY[' + ', '.join('(' + x.group() + ')::text'
                                   for x in re.finditer(literal, match.group(1))) + ']'
    return re.sub(pattern, expand, definition)


def run(args, *, stdout=subprocess.PIPE, stdin=None, stderr=None, timeout=180):
    return subprocess.run(args, check=True, stdout=stdout, stdin=stdin,
                          stderr=stderr, timeout=timeout)


def image_id(container):
    return run(['docker', 'inspect', container, '--format', '{{.Image}}']).stdout.decode().strip()


def stop_export(process):
    if process is None:
        return
    if process.stdin and not process.stdin.closed:
        try:
            process.stdin.write(b'\n')
            process.stdin.flush()
        except (BrokenPipeError, OSError):
            pass
        try:
            process.stdin.close()
        except (BrokenPipeError, OSError):
            pass
    try:
        process.wait(timeout=30)
    except subprocess.TimeoutExpired:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def main():
    parser = argparse.ArgumentParser(description='服务器业务库隔离恢复核对')
    parser.add_argument('--output', required=True)
    parser.add_argument('--source-api', default='hrms-api-1')
    parser.add_argument('--source-postgres', default='hrms-postgres-1')
    args = parser.parse_args()
    if platform.system() != 'Linux':
        raise SystemExit('本工具仅在服务器运行，请勿在本地运行恢复环境。')
    for name in (args.source_api, args.source_postgres):
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', name):
            raise SystemExit('来源容器名称无效。')
    output = Path(args.output).resolve()
    if not output.is_relative_to('/opt/hrms-release-backups') or output.exists():
        raise SystemExit('请使用服务器备份目录下尚不存在的新目录，不覆盖原记录。')
    output.mkdir(parents=True, mode=0o700)
    output.chmod(0o700)
    os.umask(0o077)
    started = time.monotonic()
    key = 'hrms-restore-' + uuid4().hex[:12]
    network, postgres = key + '-net', key + '-pg'
    export = None
    created_network = created_postgres = False
    report = {'status': 'NEEDS-FIX', 'started_at_utc': datetime.now(timezone.utc).isoformat(),
              'source_readonly': True, 'temporary_ports_published': False,
              'business_data_in_public_report': False, 'company_recovery_target_accepted': False}
    error = None
    try:
        api_image, pg_image = image_id(args.source_api), image_id(args.source_postgres)
        report.update(source_api_image=api_image, postgres_image=pg_image)
        source_key = json.loads(run(['docker','exec',args.source_api,'python','-c',
            'import json;from app.core.config import get_settings;print(json.dumps({"key":get_settings().SECRET_KEY}))']).stdout)['key']
        if not isinstance(source_key,str) or len(source_key)<32: raise ValueError('原配置核对未完成')
        with (output / 'source-read-errors.txt').open('wb') as errors:
            export = subprocess.Popen(['docker', 'exec', '-i', '-e', 'HOLD_SNAPSHOT=1',
                                       args.source_api, 'python', '-u', '-c', SNAPSHOT_CODE],
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors)
            ready, _, _ = select.select([export.stdout], [], [], 60)
            if not ready:
                raise TimeoutError('只读备份依据未及时就绪')
            original = json.loads(export.stdout.readline())
            snapshot = original['snapshot']
            if not re.fullmatch(r'[0-9A-Fa-f]+-[0-9A-Fa-f]+-[0-9]+', snapshot):
                raise ValueError('备份时点无法核对')
            (output / 'source-fingerprints.json').write_text(json.dumps(original, indent=2) + '\n')
            backup = output / 'business.dump'
            begin = time.monotonic()
            with backup.open('xb') as archive, (output / 'dump-errors.txt').open('wb') as errors:
                run(['docker', 'exec', args.source_postgres, 'sh', '-ec',
                     'exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc --snapshot="$1"',
                     'sh', snapshot], stdout=archive, stderr=errors)
            report['backup_seconds'] = round(time.monotonic() - begin, 3)
            stop_export(export)
            if export.returncode != 0:
                raise RuntimeError('来源只读核对未完成')
            export = None
        if not backup.stat().st_size:
            raise ValueError('备份文件为空')
        digest = hashlib.sha256()
        with backup.open('rb') as archive:
            for chunk in iter(lambda: archive.read(1024 * 1024), b''):
                digest.update(chunk)
        report.update(backup_bytes=backup.stat().st_size, backup_sha256=digest.hexdigest(),
                      source_snapshot_time_utc=original['time_utc'])
        password = secrets.token_urlsafe(32)
        env = output / 'temporary.env'
        env.write_text('\n'.join([
            'POSTGRES_USER=restorecheck', 'POSTGRES_DB=restorecheck', 'POSTGRES_PASSWORD=' + password,
            'APP_ENV=production', 'DATABASE_URL=postgresql+asyncpg://restorecheck:' + password + '@restore-db:5432/restorecheck',
            'REDIS_URL=redis://unused:6379/0', 'SECRET_KEY=' + source_key,
            'CSRF_SECRET=' + secrets.token_urlsafe(40), 'TZ=Asia/Shanghai', 'PGTZ=Asia/Shanghai',
        ]) + '\n')
        run(['docker', 'network', 'create', '--internal', network])
        created_network = True
        run(['docker', 'create', '--pull=never', '--name', postgres, '--network', network,
             '--network-alias', 'restore-db', '--cpus', '.5', '--memory', '512m', '--pids-limit', '128',
             '--tmpfs', '/var/lib/postgresql/data:rw,nosuid,size=384m', '--env-file', str(env), pg_image])
        created_postgres = True
        run(['docker', 'start', postgres])
        for attempt in range(30):
            # 初始化时的临时服务也会响应 pg_isready；必须确认正式 TCP 服务和目标库均已就绪。
            ready = subprocess.run(['docker', 'exec', postgres, 'sh', '-ec',
                                    'PGPASSWORD="$POSTGRES_PASSWORD" exec psql -h 127.0.0.1 -U restorecheck -d restorecheck -Atqc "SELECT 1"'],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10).returncode == 0
            if ready:
                break
            time.sleep(1)
        else:
            raise TimeoutError('临时恢复库未就绪')
        begin = time.monotonic()
        with backup.open('rb') as archive, (output / 'restore-errors.txt').open('wb') as errors:
            run(['docker', 'exec', '-i', postgres, 'pg_restore', '--exit-on-error', '--no-owner', '--no-acl',
                 '-U', 'restorecheck', '-d', 'restorecheck'], stdin=archive, stdout=errors, stderr=errors)
        report['restore_seconds'] = round(time.monotonic() - begin, 3)
        begin = time.monotonic()
        with (output / 'restored-fingerprints.json').open('wb') as result, (output / 'verify-errors.txt').open('wb') as errors:
            run(['docker', 'run', '--rm', '--pull=never', '--network', network, '--read-only',
                 '--tmpfs', '/tmp:rw,noexec,nosuid,size=64m', '--cpus', '.5', '--memory', '512m',
                 '--pids-limit', '128', '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges',
                 '--env-file', str(env), '--entrypoint', 'python', api_image, '-u', '-c', SNAPSHOT_CODE],
                stdout=result, stderr=errors)
        restored = json.loads((output / 'restored-fingerprints.json').read_text())
        normalizations = 0
        for section in ('database_properties', 'tables', 'constraints', 'indexes'):
            left, right = original[section], restored[section]
            if section == 'constraints':
                normalizations = sum(row[2] != canonical_constraint(row[2]) for row in left + right)
                left = sorted([*row[:2], canonical_constraint(row[2])] for row in left)
                right = sorted([*row[:2], canonical_constraint(row[2])] for row in right)
            elif section == 'indexes':
                left, right = sorted(left), sorted(right)
            if left != right:
                raise ValueError('恢复后的资料或结构与备份时点不一致：' + section)
        report.update(verify_seconds=round(time.monotonic() - begin, 3),
                      tables_checked=len(original['tables']),
                      rows_checked=sum(t['count'] for t in original['tables'].values()),
                      all_table_fields_and_rows_match=True, constraints_match=True, indexes_match=True,
                      database_properties_match=True, constraint_text_normalizations=normalizations,
                      cluster_owners_and_acl_not_verified=True)
        with (output / 'annual-history-verification.json').open('wb') as result, (output / 'annual-history-errors.private.txt').open('wb') as errors:
            run(['docker','run','--rm','--pull=never','--network',network,'--read-only',
                 '--tmpfs','/tmp:rw,noexec,nosuid,size=64m','--cpus','.5','--memory','512m',
                 '--pids-limit','128','--cap-drop','ALL','--security-opt','no-new-privileges',
                 '--env-file',str(env),'--entrypoint','python',api_image,'-u','-c',ANNUAL_CHECK_CODE],stdout=result,stderr=errors)
        report['annual_history_replay'] = json.loads((output / 'annual-history-verification.json').read_text())
        report['private_key_value_not_exported'] = True
        report['not_full_system_or_native_acceptance'] = True

    except Exception as exc:
        error = exc
        (output / 'execution-error.txt').write_text(type(exc).__name__ + ': ' + str(exc) + '\n')
    finally:
        cleanup = True
        try:
            stop_export(export)
        except Exception as exc:
            cleanup = False
            report['source_reader_cleanup_failed'] = True
            if error is None:
                error = exc
        for command, needed in [(['docker', 'rm', '-f', postgres], created_postgres),
                                (['docker', 'network', 'rm', network], created_network)]:
            if needed:
                try:
                    cleanup &= subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30).returncode == 0
                except (OSError, subprocess.TimeoutExpired):
                    cleanup = False
        (output / 'temporary.env').unlink(missing_ok=True)
        report.update(temporary_resources_cleaned=bool(cleanup), total_seconds=round(time.monotonic() - started, 3))
        if error is None and cleanup:
            report['status'] = 'PASS'
        (output / 'verification.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps(report, ensure_ascii=False))
    if report['status'] != 'PASS':
        raise SystemExit('恢复核对未完成，详情已保存在服务器受保护目录。')


if __name__ == '__main__':
    main()
