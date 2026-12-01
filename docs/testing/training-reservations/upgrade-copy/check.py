"""仅服务器：新备份独立实操库，把副本0055升级0061；不切换任何服务。"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import importlib.util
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
from urllib.parse import unquote, urlsplit
from uuid import uuid4


ROOT = Path('/opt/hrms-release-backups')
SOURCE_API = 'mk-select-demo-api'
SOURCE_REVISION = '0055_annual_balance_events'
TARGET_REVISION = '0061_legacy_payroll_doc_links'
API_IMAGE = 'sha256:d0665bb4f863e349c4ee1f956ab7008f12629cbbd24827e63ddddd197cd1b392'
SOURCE_COMMIT = '3787410687fa16eb98c2f1b3c810bb43db0b93ce'
MANIFEST_SHA = '2950367175ee75b314ac913305fac003ae6672e7c4b5539214ef0a1bf32b983a'
RESTORE_HELPER_SHA = 'c81a2a9b51264dc67b6a37bc81616f966a2ec2f69b5cb414dd92910ad19ca212'
NEW_TABLES = {'payroll_annual_recovery','payroll_annual_recovery_event','legacy_payroll_employee','legacy_payroll_employee_version','legacy_payroll_wage','legacy_payroll_wage_version','payroll_annual_opening_review','payroll_source_blob','payroll_source_document','training_reservation','legacy_payroll_document_link','legacy_payroll_document_cell'}

# 仅在恢复副本中调用各版本自己的校验；不把旧样本行数或金额当成当前值。
SIGNATURE_CODE = r'''
import asyncio,json
from collections import defaultdict
from sqlalchemy import select,text
from app.core.db import get_sessionmaker,get_engine
from app.core.config import get_settings
from app.models.annual_payment import AnnualPaymentPlan,AnnualPayrollRecord
from app.api.annual_payments import _verify
from app.services.annual_payment_ledger import history
async def main():
 assert get_settings().DATABASE_URL.endswith('/restorecheck')
 async with get_sessionmaker()() as db:
  await db.execute(text('SET TRANSACTION READ ONLY'))
  groups=defaultdict(list)
  plans=(await db.scalars(select(AnnualPaymentPlan).order_by(AnnualPaymentPlan.employee_id,AnnualPaymentPlan.year,AnnualPaymentPlan.version))).all()
  for row in plans:groups[(row.employee_id,row.year)].append(row)
  for rows in groups.values():_verify(rows)
  records=(await db.scalars(select(AnnualPayrollRecord).order_by(AnnualPayrollRecord.id))).all()
  pairs={(row.employee_id,int(row.period[:4])) for row in records}
  for eid,year in sorted(pairs):await history(db,eid,year)
  print(json.dumps(dict(plan_rows=len(plans),plan_groups=len(groups),annual_records=len(records),history_groups=len(pairs),signatures_valid=True,no_business_writes=True)))
 await get_engine().dispose()
asyncio.run(main())
'''

SOURCE_PROBE = r'''
import asyncio,json,os
from sqlalchemy import text
from app.core.config import get_settings
from app.core.db import get_engine
async def main():
 settings=get_settings();engine=get_engine()
 async with engine.connect() as db:
  await db.execute(text('SET TRANSACTION READ ONLY'))
  revision=await db.scalar(text('SELECT version_num FROM alembic_version'))
 print(json.dumps(dict(revision=revision,key_matches_existing_environment=settings.SECRET_KEY==os.environ.get('SECRET_KEY'),database_matches_existing_environment=settings.DATABASE_URL==os.environ.get('DATABASE_URL'))))
 await engine.dispose()
asyncio.run(main())
'''


def digest(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def protected_path(value):
    path = Path(value).resolve()
    if path == ROOT or not path.is_relative_to(ROOT):
        raise ValueError('只允许服务器受保护备份目录内的路径')
    return path


def environment(state):
    return dict(item.split('=', 1) for item in state['Config']['Env'])


def main():
    parser = argparse.ArgumentParser(description='只准备新备份及隔离副本升级，不发布')
    parser.add_argument('--output', required=True, help='尚不存在的新目录；不接收旧备份')
    parser.add_argument('--source-postgres', required=True, help='独立实操库的mk-select-demo-前缀容器')
    parser.add_argument('--restore-helper', required=True, help='原恢复助手，须与归档SHA一致')
    parser.add_argument('--source-manifest', required=True, help='R43的727份来源清单')
    args = parser.parse_args()
    if platform.system() != 'Linux':
        raise SystemExit('仅在服务器运行；本地不要执行。')
    if not re.fullmatch(r'mk-select-demo-[A-Za-z0-9_.-]+', args.source_postgres):
        raise SystemExit('只允许独立实操库容器，不接受正式库名称。')
    output = protected_path(args.output)
    if output.exists():
        raise SystemExit('输出目录已存在；请另建新目录，不复用旧备份。')
    helper_path, manifest_path = protected_path(args.restore_helper), protected_path(args.source_manifest)
    if digest(helper_path) != RESTORE_HELPER_SHA or digest(manifest_path) != MANIFEST_SHA:
        raise SystemExit('助手或R43来源清单与指定原件不一致。')
    manifest = json.loads(manifest_path.read_text())
    if manifest['revision'] != SOURCE_COMMIT or len(manifest['files']) != 727:
        raise SystemExit('本脚本仅适用于R43的727份来源。')
    spec = importlib.util.spec_from_file_location('archived_restore_helper', helper_path)
    helper = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    spec.loader.exec_module(helper)  # 原助手只定义函数，不调用其main。
    os.umask(0o077)
    output.mkdir(mode=0o700)
    key = 'r43-upgrade-copy-' + uuid4().hex[:12]
    network, postgres = key + '-net', key + '-pg'
    readers, exporter = set(), None
    env_path = output / 'temporary.private.env'
    log = (output / 'operations.private.log').open('xb')
    report = dict(status='NEEDS-FIX', scope='FRESH_DEMO_BACKUP_AND_ISOLATED_COPY_UPGRADE_ONLY',
                  started_at_utc=datetime.now(timezone.utc).isoformat(), source_files=727,
                  target_api_image=API_IMAGE,
                  database_copy_only=True,
                  source_manifest_sha256=MANIFEST_SHA, restore_helper_sha256=RESTORE_HELPER_SHA,
                  formal_operations_performed=False, demo_write_operations_performed=False,
                  ports_published=False, not_full_safari_release_or_company_acceptance=True)
    original = source_states = None
    error = None
    source_reader_tag = key + '-source'
    (output / 'source-reader-tag.private.txt').write_text(source_reader_tag + '\n')

    def run(command, **kwargs):
        return subprocess.run(command, check=True, stdout=log, stderr=log, timeout=180, **kwargs)

    def capture(command, **kwargs):
        # 配置仅通过进程内部管道读取，不打印或落盘容器inspect返回值。
        return subprocess.run(command, check=True, stdout=subprocess.PIPE, stderr=log,
                              timeout=180, **kwargs).stdout

    def inspect(name):
        return json.loads(capture(['docker', 'inspect', name]))[0]

    def exists(kind, name):
        result = subprocess.run(['docker', kind, 'inspect', name], stdout=subprocess.DEVNULL,
                                stderr=subprocess.PIPE, timeout=15)
        if result.returncode == 0:
            return True
        if result.returncode == 1 and any(value in result.stderr for value in
                (b'No such object', b'No such container', b'not found')):
            return False
        raise RuntimeError('无法确认本次临时资源是否存在')

    def source_snapshot():
        return json.loads(capture(['docker', 'exec', '-i', SOURCE_API, 'python', '-'],
                                  input=tagged_source_code(helper.SNAPSHOT_CODE, 'connection', 3).encode()))

    def tagged_source_code(code, connection, indent):
        needle = "await " + connection + ".execute(text('SET TRANSACTION READ ONLY'))"
        if code.count(needle) != 1:
            raise ValueError('只读助手的事务定义与归档不符')
        padding = '\n' + ' ' * indent
        setting = "SET LOCAL application_name = '" + source_reader_tag + "'"
        added = padding + 'await ' + connection + '.execute(text(' + repr(setting) + '))'
        added += padding + 'await ' + connection + '.execute(text("SET LOCAL statement_timeout = \'60s\'"))'
        return code.replace(needle, needle + added)

    def equal_snapshot(left, right):
        return all(left[section] == right[section]
                   for section in ('tables', 'constraints', 'indexes', 'database_properties'))

    def clone_command(image, command, *, code=None):
        name = key + '-reader-' + uuid4().hex[:8]
        readers.add(name)
        argv = ['docker', 'run', '--rm', '--name', name, '--pull=never', '--network', network,
                '--read-only', '--tmpfs', '/tmp:rw,nosuid,size=64m', '--cpus', '.25',
                '--memory', '512m', '--pids-limit', '128', '--cap-drop', 'ALL',
                '--security-opt', 'no-new-privileges', '--env-file', str(env_path)]
        if code is not None:
            return json.loads(capture(argv + ['-i', '--entrypoint', 'python', image, '-'], input=code.encode()))
        run(argv + [image] + command)

    try:
        source_states = {name: inspect(name) for name in (SOURCE_API, args.source_postgres)}
        api_state, pg_state = source_states[SOURCE_API], source_states[args.source_postgres]
        report.update(source_api_image=api_state['Image'], postgres_image=pg_state['Image'],
                      preparation_script_sha256=digest(Path(__file__)))
        api_env, pg_env = environment(api_state), environment(pg_state)
        url = urlsplit(api_env['DATABASE_URL'])
        shared = set(api_state['NetworkSettings']['Networks']) & set(pg_state['NetworkSettings']['Networks'])
        aliases = {args.source_postgres}
        for name in shared:
            aliases.update(pg_state['NetworkSettings']['Networks'][name].get('Aliases') or [])
        if (not shared or url.hostname not in aliases or unquote(url.path.lstrip('/')) != pg_env['POSTGRES_DB']
                or unquote(url.username or '') != pg_env['POSTGRES_USER']):
            raise ValueError('实操API与指定数据库容器无法对应')
        probe = json.loads(capture(['docker', 'exec', SOURCE_API, 'python', '-c', tagged_source_code(SOURCE_PROBE, 'db', 2)]))
        if probe != dict(revision=SOURCE_REVISION, key_matches_existing_environment=True,
                         database_matches_existing_environment=True):
            raise ValueError('来源须为0055，且使用服务器现有配置')
        source_key = api_env['SECRET_KEY']
        if len(source_key) < 32 or '\n' in source_key or '\r' in source_key:
            raise ValueError('服务器现有校验凭据不能用于本次副本核对')
        metadata = json.loads(capture(['docker', 'image', 'inspect', API_IMAGE]))[0]
        labels = metadata['Config'].get('Labels') or {}
        if metadata['Id'] != API_IMAGE or labels.get('io.hrms.source-manifest-sha256') != MANIFEST_SHA or labels.get('org.opencontainers.image.revision') != SOURCE_COMMIT:
            raise ValueError('升级镜像与R43来源不一致')
        before = source_snapshot()
        if len(before['tables']) != 109 or NEW_TABLES & set(before['tables']):
            raise ValueError('来源不是预期109类0055资料')
        exporter = subprocess.Popen(['docker', 'exec', '-i', '-e', 'HOLD_SNAPSHOT=1', SOURCE_API,
                                     'python', '-u', '-c', tagged_source_code(helper.SNAPSHOT_CODE, 'connection', 3)], stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=log)
        if not select.select([exporter.stdout], [], [], 60)[0]:
            raise TimeoutError('本次只读备份快照未就绪')
        original = json.loads(exporter.stdout.readline())
        if not equal_snapshot(before, original) or not re.fullmatch(r'[0-9A-Fa-f]+-[0-9A-Fa-f]+-[0-9]+', original['snapshot']):
            raise ValueError('来源在备份开始前发生变化')
        if datetime.fromisoformat(original['time_utc']) < datetime.fromisoformat(report['started_at_utc']):
            raise ValueError('备份快照早于本次执行，不能作为新备份')
        (output / 'source-fingerprints.private.json').write_text(json.dumps(original) + '\n')
        backup = output / 'fresh-business.dump'
        with backup.open('xb') as stream:
            subprocess.run(['docker', 'exec', args.source_postgres, 'sh', '-ec',
                            'exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc --snapshot="$1"',
                            'sh', original['snapshot']], check=True, stdout=stream, stderr=log, timeout=180)
        helper.stop_export(exporter)
        if exporter.returncode != 0 or not backup.stat().st_size:
            raise ValueError('本次备份未完整结束')
        exporter = None
        if not equal_snapshot(original, source_snapshot()):
            raise ValueError('备份期间源库资料发生变化')
        report.update(backup_created_in_this_run=True, backup_snapshot_time_utc=original['time_utc'],
                      backup_sha256=digest(backup), backup_bytes=backup.stat().st_size)
        password = secrets.token_urlsafe(32)
        env_path.write_text('\n'.join(['POSTGRES_USER=restorecheck', 'POSTGRES_DB=restorecheck',
            'POSTGRES_PASSWORD=' + password, 'APP_ENV=production',
            'DATABASE_URL=postgresql+asyncpg://restorecheck:' + password + '@restore-db:5432/restorecheck',
            'REDIS_URL=redis://unused:6379/0', 'SECRET_KEY=' + source_key,
            'CSRF_SECRET=' + secrets.token_urlsafe(40), 'TZ=Asia/Shanghai', 'PGTZ=Asia/Shanghai']) + '\n')
        run(['docker', 'network', 'create', '--internal', network])
        run(['docker', 'create', '--pull=never', '--name', postgres, '--network', network,
             '--network-alias', 'restore-db', '--cpus', '.25', '--memory', '512m', '--pids-limit', '128',
             '--tmpfs', '/var/lib/postgresql/data:rw,nosuid,size=384m', '--env-file', str(env_path), pg_state['Image']])
        if inspect(postgres)['HostConfig'].get('PortBindings'):
            raise ValueError('临时副本不得开放外部端口')
        run(['docker', 'start', postgres])
        for _ in range(40):
            if subprocess.run(['docker', 'exec', postgres, 'sh', '-ec',
                    'PGPASSWORD="$POSTGRES_PASSWORD" exec psql -h 127.0.0.1 -U restorecheck -d restorecheck -Atqc "SELECT 1"'],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10).returncode == 0:
                break
            time.sleep(1)
        else:
            raise TimeoutError('临时副本未就绪')
        with backup.open('rb') as stream:
            run(['docker', 'exec', '-i', postgres, 'pg_restore', '--exit-on-error', '--no-owner', '--no-acl',
                 '-U', 'restorecheck', '-d', 'restorecheck'], stdin=stream)
        snapshot = helper.SNAPSHOT_CODE.replace('engine=get_engine()',
                    "engine=get_engine()\n assert str(engine.url).endswith('/restorecheck')")
        restored = clone_command(api_state['Image'], [], code=snapshot)
        for section in ('tables', 'constraints', 'indexes', 'database_properties'):
            if original[section] != restored[section]:
                raise ValueError('新备份恢复后的原资料或结构不一致')
        history_before = clone_command(api_state['Image'], [], code=SIGNATURE_CODE)
        clone_command(API_IMAGE, ['alembic', 'upgrade', TARGET_REVISION])
        assert snapshot.count('    rows=(await connection.execute') == 1
        # 保留全部原字段逐行核对，同时逐条检查旧培训计划仍可直接报名。
        projected = snapshot.replace('    rows=(await connection.execute', '    if name == \'training_plan\':\n     assert columns[-1][0:4] == (\'approval_required\', \'boolean\', \'NO\', \'false\') and sum(c[0] == \'approval_required\' for c in columns) == 1\n     assert await connection.scalar(text(\'SELECT count(*) FROM training_plan WHERE approval_required IS DISTINCT FROM false\')) == 0\n     columns=columns[:-1]\n     rows=(await connection.execute(text("SELECT (to_jsonb(t) - \'approval_required\')::text FROM training_plan t"))).scalars().all()\n    else:\n     rows=(await connection.execute')
        after = clone_command(API_IMAGE, [], code=projected)
        for label, value in [('before', restored), ('after', after)]:
            (output / (label + '-fingerprints.private.json')).write_text(json.dumps(value) + '\n')
        if set(after['tables']) != set(restored['tables']) | NEW_TABLES:
            raise ValueError('升级后的表范围不符')
        for name, value in restored['tables'].items():
            current = after['tables'][name]
            if value['columns'] != current['columns'] or (name != 'alembic_version' and value != current):
                raise ValueError('升级改变了原资料字段或记录')
            if name == 'alembic_version' and not value['count'] == current['count'] == 1:
                raise ValueError('迁移记录数量不符')
        if any(after['tables'][name]['count'] for name in NEW_TABLES):
            raise ValueError('新增十二表不是空表')
        for section in ('constraints', 'indexes'):
            old_table_rows = [row for row in after[section] if row[0] not in NEW_TABLES]
            added = [row for row in old_table_rows if row[:2] == ['payroll_annual_plan','uq_annual_plan_employee_year_id']]
            if len(added) != 1 or '(employee_id, year, id)' not in added[0][2] or 'UNIQUE' not in added[0][2]:
                raise ValueError('原年度计划新增的唯一约束或索引不符')
            if restored[section] != [row for row in old_table_rows if row != added[0]]:
                raise ValueError('原约束或索引变化')
        if restored['database_properties'] != after['database_properties']:
            raise ValueError('库属性变化')
        revision = clone_command(API_IMAGE, [], code=SOURCE_PROBE)
        if revision['revision'] != TARGET_REVISION:
            raise ValueError('升级未到0061')
        history_after = clone_command(API_IMAGE, [], code=SIGNATURE_CODE)
        if history_before != history_after or not history_after['signatures_valid']:
            raise ValueError('原年度记录或签名无法按原值核对')
        report.update(copy_upgrade_checks_passed=True, source_revision=SOURCE_REVISION,
                      target_revision=TARGET_REVISION, original_tables_checked=109,
                      original_rows_checked=sum(row['count'] for row in original['tables'].values()),
                      original_fields_rows_constraints_indexes_preserved_except_migration_marker=True,
                      accounts_and_old_payroll_signature_fields_preserved=True,
                      annual_plan_and_record_signature_checks=history_after, all_twelve_new_tables_empty=True, new_plan_owner_constraint_and_index_checked=True,
                      existing_plans_remain_direct_enrollment=True, database_properties_preserved=True)
    except BaseException as exc:
        error = exc
        report['error_type'] = type(exc).__name__  # 不公开异常正文、原数据、SQL或配置。
    finally:
        clean = True
        try:
            helper.stop_export(exporter)
        except Exception:
            clean = False
        # 名称均在本次生成；即使create命令超时，也检查实际是否已创建。
        for name in readers | {postgres}:
            try:
                if exists('container', name):
                    clean &= subprocess.run(['docker', 'rm', '-f', name], stdout=log, stderr=log, timeout=30).returncode == 0
                clean &= not exists('container', name)
            except Exception:
                clean = False
        try:
            if exists('network', network):
                clean &= subprocess.run(['docker', 'network', 'rm', network], stdout=log, stderr=log, timeout=30).returncode == 0
            clean &= not exists('network', network)
        except Exception:
            clean = False
        try:
            env_path.unlink(missing_ok=True)
        except Exception:
            clean = False
        try:
            unchanged = original is not None and equal_snapshot(original, source_snapshot())
            for name, old in (source_states or {}).items():
                now = inspect(name)
                unchanged &= all(old[field] == now[field] for field in ('Id', 'Image', 'Config'))
                unchanged &= old['State']['StartedAt'] == now['State']['StartedAt']
            report['source_fields_rows_and_container_configuration_unchanged'] = bool(unchanged)
        except Exception:
            report['source_fields_rows_and_container_configuration_unchanged'] = False
        try:
            sql = "SELECT count(*) FROM pg_stat_activity WHERE application_name='" + source_reader_tag + "' AND pid<>pg_backend_pid()"
            remaining = capture(['docker', 'exec', args.source_postgres, 'sh', '-ec',
                'PGOPTIONS="-c default_transaction_read_only=on -c statement_timeout=5000" exec psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atqc "$1"',
                'sh', sql]).strip()
            report['source_read_connections_cleared'] = remaining == b'0'
            clean &= report['source_read_connections_cleared']
        except Exception:
            report['source_read_connections_cleared'] = False
            clean = False
        report['temporary_resources_cleaned'] = clean
        if error is None and clean and report.get('copy_upgrade_checks_passed') and report['source_fields_rows_and_container_configuration_unchanged']:
            report['status'] = 'PASS'
        (output / 'verification.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
        log.close()
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report['status'] == 'PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
