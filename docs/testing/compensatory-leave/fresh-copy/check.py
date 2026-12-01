"""服务器上从当前0065独立实操库新做备份，在副本核对调休0072升级，并独立恢复原版本。"""
from __future__ import annotations
import argparse
import ast
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import secrets
import select
import subprocess
import sys
import time
from urllib.parse import quote, unquote, urlsplit
from uuid import uuid4

ROOT = Path('/opt/hrms-release-backups')
TARGET = '0072_comp_expiry_policy'
LABEL = 'io.hrms.upgrade-0072-check'


class CheckError(ValueError):
    pass


def require(ok, message):
    if not ok: raise CheckError(message)


def digest(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''): h.update(chunk)
    return h.hexdigest()


def protected(value):
    path=Path(value).resolve()
    require(path != ROOT and path.is_relative_to(ROOT),'输入和结果须位于服务器受保护备份目录')
    return path


def env(info):
    return dict(x.split('=',1) for x in info['Config']['Env'])


def save(path,data):
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n'); os.chmod(path,0o600)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('switch-state','switch-tool','switch-tool-sha256','image','manifest','manifest-sha256','output'):
        parser.add_argument('--'+name,required=True)
    args=parser.parse_args()
    require(platform.system()=='Linux','只允许在服务器运行，本地不执行')
    output=protected(args.output); require(not output.exists(),'结果目录已存在，请另用新目录')
    state_path,tool_path,manifest_path=(protected(x) for x in (args.switch_state,args.switch_tool,args.manifest))
    require(digest(tool_path)==args.switch_tool_sha256,'R4切换工具摘要不符')
    require(digest(manifest_path)==args.manifest_sha256,'候选来源清单摘要不符')
    require(re.fullmatch(r'sha256:[0-9a-f]{64}',args.image),'候选须使用完整镜像编号')
    state=json.loads(state_path.read_text()); require(state.get('phase')=='ACTIVE','0065独立实操切换没有完整成功记录')
    # 只取已成功R4定义中的读取代码，不导入或运行其准备、切换、回退方法。
    tree=ast.parse(tool_path.read_text())
    cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='Switch')
    fn=next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=='annual_history')
    annual_code=next(ast.literal_eval(n.value) for n in fn.body if isinstance(n,ast.Assign)
        and any(isinstance(t,ast.Name) and t.id=='code' for t in n.targets))
    require("SET TRANSACTION READ ONLY" in annual_code,'R4年度读取不符合只读约定')
    helper_path=tool_path.with_name('verify-backup-restore.py')
    require(digest(helper_path)==state['restore_helper_sha256'],'R4只读恢复助手摘要不符')
    spec=importlib.util.spec_from_file_location('verified_restore_reader',helper_path)
    helper=importlib.util.module_from_spec(spec); sys.dont_write_bytecode=True; spec.loader.exec_module(helper)
    os.umask(0o077); output.mkdir(mode=0o700)
    log=(output/'operations.private.log').open('xb')
    key='mk-select-demo-0072-check-'+uuid4().hex[:10]
    network,pg=key+'-net',key+'-pg'; readers=set(); exporter=None
    env_path=output/'copy.private.env'; pg_env_path=output/'postgres.private.env'
    report=dict(status='RUNNING',scope='FRESH_DEMO_0065_TO_0072_WITH_INDEPENDENT_0065_RESTORE',source_kind='current0065',
        started_at_utc=datetime.now(timezone.utc).isoformat(),check_id=key,
        target_revision=TARGET,source_manifest_sha256=args.manifest_sha256,
        switch_tool_sha256=args.switch_tool_sha256,restore_helper_sha256=state['restore_helper_sha256'],
        formal_operations_performed=False,entry_operations_performed=False,ports_published=False,
        not_safari_or_release_acceptance=True)
    before=source_infos=None; source_api=source_pg=None; error=None

    def run(command,*,data=None,timeout=180,stdout=subprocess.PIPE):
        return subprocess.run(command,input=data,stdout=stdout,stderr=log,check=True,timeout=timeout).stdout
    def inspect(name): return json.loads(run(['docker','container','inspect',name]))[0]
    def exists(kind,name):
        result=subprocess.run(['docker',kind,'inspect',name],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=20)
        if result.returncode==0:return json.loads(result.stdout)[0]
        missing_named_network=(kind=='network' and ('network '+name+' not found').encode() in result.stderr)
        if result.returncode==1 and (missing_named_network or any(x in result.stderr for x in (b'No such object',b'No such container',b'No such network'))):return None
        raise RuntimeError('无法确认本次资源状态')
    def step(label): report['step']=label; save(output/'verification.json',report)
    def tagged(code,variable,spaces):
        needle="await "+variable+".execute(text('SET TRANSACTION READ ONLY'))"
        require(code.count(needle)==1,'只读核对代码接口不符')
        return code.replace(needle,needle+'\n'+' '*spaces+'await '+variable+'.execute(text('+repr("SET LOCAL application_name = '"+key+"'")+'))'
            +'\n'+' '*spaces+'await '+variable+'.execute(text("SET LOCAL statement_timeout = \'60s\'"))')
    snapshot_code=tagged(helper.SNAPSHOT_CODE,'connection',3)
    history_code=tagged(annual_code,'db',2)
    def source_read(code): return json.loads(run(['docker','exec','-i',source_api['Id'],'python','-'],data=code.encode()))
    def probe(image,code):
        name=key+'-reader-'+uuid4().hex[:6]; readers.add(name)
        return json.loads(run(['docker','run','--rm','--pull=never','--name',name,'--label',LABEL+'='+key,
            '--network',network,'--read-only','--tmpfs','/tmp:rw,nosuid,size=64m','--cpus','.25',
            '--memory','512m','--pids-limit','128','--env-file',str(env_path),'-i','--entrypoint','python',image,'-'],data=code.encode()))
    def same(left,right):
        for part in ('tables','constraints','indexes','database_properties'):
            a,b=left[part],right[part]
            if part=='constraints':a,b=(sorted([*r[:2],helper.canonical_constraint(r[2])] for r in x) for x in (a,b))
            require(a==b,'原资料或结构不一致：'+part)
    def source_unchanged():
        same(before,source_read(snapshot_code))
        for old in source_infos:
            now=inspect(old['Id'])
            require(now['Id']==old['Id'] and now['Image']==old['Image'] and now['Config']==old['Config']
                and now['HostConfig']==old['HostConfig'] and now['State']['StartedAt']==old['State']['StartedAt']
                and now['State']['Running'],'原实操容器或运行配置变化')

    try:
        step('核对当前0065实操容器及候选镜像来源')
        source_api=inspect(state['candidate_ids']['api']); source_pg=inspect(state['candidate_ids']['postgres'])
        expected='0065_contract_manual_change'
        for info in (source_api,source_pg):
            require((info['Config'].get('Labels') or {}).get('io.hrms.demo-switch')==state['key'],'来源容器不属于当前实操环境')
        source_infos=[source_api,source_pg]
        require(all(x['State']['Running'] and x['Name'].lstrip('/').startswith('mk-select-demo-') for x in source_infos),'只允许运行中的独立实操源容器')
        require(not source_pg['HostConfig'].get('PortBindings'),'来源数据库不能开放对外端口')
        api_env,pg_env=env(source_api),env(source_pg); url=urlsplit(api_env['DATABASE_URL'])
        shared=set(source_api['NetworkSettings']['Networks'])&set(source_pg['NetworkSettings']['Networks'])
        aliases={source_pg['Name'].lstrip('/')}
        for name in shared:aliases.update(source_pg['NetworkSettings']['Networks'][name].get('Aliases') or [])
        require(shared and url.hostname in aliases and unquote(url.path.lstrip('/'))==pg_env['POSTGRES_DB']
            and unquote(url.username or '')==pg_env['POSTGRES_USER'],'来源API没有使用指定的实操库')
        target=json.loads(run(['docker','image','inspect',args.image]))[0]
        manifest=json.loads(manifest_path.read_text()); labels=target['Config'].get('Labels') or {}
        require(target['Id']==args.image and labels.get('io.hrms.source-manifest-sha256')==args.manifest_sha256
            and labels.get('org.opencontainers.image.revision')==manifest['revision'],'候选镜像与源码清单不符')
        for name,h in manifest['files'].items():
            part=PurePosixPath(name)
            require(not part.is_absolute() and '..' not in part.parts and re.fullmatch(r'[0-9a-f]{64}',h),'来源清单路径或摘要无效')
        pinned_migrations = {
            '0066_salary_adjust_approval.py': 'a38a607917c29bab95a00ce0f2ab1217715d83964cb01c4310dc50da3b0ea522',
            '0067_payroll_salary_rate_basis.py': '00f6894f843eafa411615a69cc9a547bdb6663e1ded303daf3094a2dd8406edf',
            '0068_salary_contract_basis.py': 'e4dea297fc05fea5c0f0f93045d08b4b32f72827db5260a3ed2f0f43150a2c7c',
            '0069_insurance_monthly_changes.py': '6ca7a9835b55bbc50cc7efe99df4b4beb0e1aa74dee25a75dd7f13131bcd4b0d',
            '0070_leave_balance_settings.py': '3f2937348d8adc87cec17cfbc719a07a3ee16b5fab27c411b90befc6c7d38aa8',
            '0070_payroll_insurance_basis.py': '0d33a2d493da4c2c33d44c727707f8c81f18d6955fe946cd96136dd66a06561b',
            '0071_overtime_leave_credit.py': 'b52bf641831626759cd1aaed4d2673142bbb1873735689979e0da789fd2851ce',
            '0072_comp_expiry_policy.py': '33e0004808273c5d1c7eefeea6b8b340f2abdaff993d593e60f0acee4540de75',
        }
        migrations = tuple(pinned_migrations)
        require(all('apps/api/alembic/versions/'+name in manifest['files'] for name in migrations),'候选缺少指定迁移')
        checked='import pathlib,hashlib,json\nnames='+repr(migrations)+'\nprint(json.dumps({name:hashlib.sha256((pathlib.Path("/app/alembic/versions")/name).read_bytes()).hexdigest() for name in names}))'
        audit_name=key+'-image-audit'; readers.add(audit_name)
        actual=json.loads(run(['docker','run','--rm','--pull=never','--name',audit_name,'--label',LABEL+'='+key,'--network','none','--read-only','--cpus','.25',
            '--memory','128m','--entrypoint','python',args.image,'-c',checked]))
        require(all(actual.get(name)==manifest['files']['apps/api/alembic/versions/'+name] for name in migrations),'镜像中的迁移与来源清单不同')
        require(actual == pinned_migrations, '实际迁移与指定版本的文件不同')
        report.update(migration_count=len(actual), migration_reference='5e127b43',
                      candidate_revision=manifest['revision'], migrations_match_reference=True)
        revision=run(['docker','exec',source_pg['Id'],'sh','-ec','exec psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atqc "SELECT version_num FROM alembic_version"']).decode().strip()
        require(revision==expected,'来源库版本不同，不能套用本次副本升级')
        report.update(source_revision=expected,target_api_image=args.image,source_api_image=source_api['Image'])
        step('导出本次只读一致性备份，源库保持运行')
        exporter=subprocess.Popen(['docker','exec','-i','-e','HOLD_SNAPSHOT=1',source_api['Id'],'python','-u','-c',snapshot_code],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=log)
        require(select.select([exporter.stdout],[],[],60)[0],'备份快照未就绪')
        before=json.loads(exporter.stdout.readline())
        require(re.fullmatch(r'[0-9A-Fa-f]+-[0-9A-Fa-f]+-[0-9]+',before['snapshot']),'快照编号无效')
        require(datetime.fromisoformat(before['time_utc'])>=datetime.fromisoformat(report['started_at_utc']),'本次导出没有采用新的备份时点')
        save(output/'source-fingerprints.private.json',before)
        with (output/'fresh-source.dump').open('xb') as archive:
            run(['docker','exec','-e','PGAPPNAME='+key+'-dump',source_pg['Id'],'sh','-ec','exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc --snapshot="$1"','sh',before['snapshot']],stdout=archive)
        helper.stop_export(exporter); require(exporter.returncode==0,'只读导出事务没有正常结束'); exporter=None
        source_unchanged(); old_history=source_read(history_code)
        require((output/'fresh-source.dump').stat().st_size>0,'新备份文件为空')
        report.update(backup_sha256=digest(output/'fresh-source.dump'),backup_created_in_this_run=True,
            backup_snapshot_time_utc=before['time_utc'],backup_bytes=(output/'fresh-source.dump').stat().st_size)
        password=secrets.token_urlsafe(32)
        values=dict(api_env,POSTGRES_USER='restorecheck',POSTGRES_DB='restorecheck',POSTGRES_PASSWORD=password,
            DATABASE_URL='postgresql+asyncpg://restorecheck:'+quote(password,safe='')+'@restore-db:5432/restorecheck',
            REDIS_URL='redis://unused:6379/0')
        require(all('\n' not in v and '\r' not in v for v in values.values()),'原配置包含不支持的换行')
        env_path.write_text(''.join(k+'='+v+'\n' for k,v in values.items())); os.chmod(env_path,0o600)
        pg_values={k:v for k,v in pg_env.items() if k in ('TZ','PGTZ','LANG','LC_ALL','POSTGRES_INITDB_ARGS')}
        pg_values.update(POSTGRES_USER='restorecheck',POSTGRES_DB='restorecheck',POSTGRES_PASSWORD=password,POSTGRES_HOST_AUTH_METHOD='scram-sha-256')
        require(all('\n' not in v and '\r' not in v for v in pg_values.values()),'数据库配置包含不支持的换行')
        pg_env_path.write_text(''.join(k+'='+v+'\n' for k,v in pg_values.items())); os.chmod(pg_env_path,0o600)
        step('恢复无对外端口的独立临时库，并核对恢复前后资料')
        run(['docker','network','create','--internal','--label',LABEL+'='+key,network])
        run(['docker','create','--pull=never','--name',pg,'--label',LABEL+'='+key,'--network',network,
            '--network-alias','restore-db','--cpus','.25','--memory','512m','--pids-limit','128',
            '--tmpfs','/var/lib/postgresql/data:rw,nosuid,size=384m','--env-file',str(pg_env_path),source_pg['Image']])
        require(not inspect(pg)['HostConfig'].get('PortBindings'),'临时库不得开放端口')
        run(['docker','start',pg])
        for _ in range(45):
            try:
                run(['docker','exec',pg,'sh','-ec','PGPASSWORD="$POSTGRES_PASSWORD" exec psql -h 127.0.0.1 -U restorecheck -d restorecheck -Atqc "SELECT 1"'],timeout=10);break
            except subprocess.SubprocessError:time.sleep(1)
        else:raise CheckError('临时库没有就绪')
        with (output/'fresh-source.dump').open('rb') as archive:
            subprocess.run(['docker','exec','-i',pg,'pg_restore','--exit-on-error','--no-owner','--no-acl','-U','restorecheck','-d','restorecheck'],
                stdin=archive,stdout=log,stderr=log,check=True,timeout=180)
        same(before,probe(source_api['Image'],snapshot_code))
        def upgrade_to(revision):
            migrate="import subprocess,json;subprocess.run(['alembic','upgrade',"+repr(revision)+"],check=True,stdout=subprocess.DEVNULL);print('{}')"
            probe(args.image,migrate)
            actual=run(['docker','exec',pg,'psql','-U','restorecheck','-d','restorecheck','-Atqc','SELECT version_num FROM alembic_version']).decode().strip()
            require(actual==revision,'副本实际版本不符')

        def query(sql, database='restorecheck'):
            return run(['docker', 'exec', '-e', 'PGOPTIONS=-c timezone=UTC', pg,
                        'psql', '-X', '-v', 'ON_ERROR_STOP=1', '-U', 'restorecheck',
                        '-d', database, '-qAtc', sql]).decode().splitlines()

        def column_types():
            rows = query("""SELECT json_build_array(c.relname, a.attname,
                          format_type(a.atttypid, a.atttypmod))::text
                          FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid
                          JOIN pg_namespace n ON n.oid=c.relnamespace
                          WHERE n.nspname='public' AND c.relkind='r'
                          AND a.attnum>0 AND NOT a.attisdropped""")
            return {(t, c): v for t, c, v in map(json.loads, rows)}

        new_fields = {
            'payroll_detail': {'salary_rate_basis':'json', 'insurance_basis':'json'},
            'leave_type': {
                'balance_unit':'character varying(8)', 'balance_step':'numeric(12,6)',
                'allow_overdraft':'boolean', 'overdraft_limit':'numeric(12,6)',
                'comp_expiry_mode':'character varying(20)', 'comp_expiry_month':'integer',
                'comp_expiry_anchor_year':'integer',
            },
        }
        added = {'salary_adjust_approval_effect', 'salary_contract_basis', 'insurance_monthly_change',
                 'insurance_monthly_component', 'overtime_leave_credit'}
        original_types = column_types()
        require(query('SELECT version_num FROM alembic_version') == [expected], '首次恢复版本不同')
        require(probe(source_api['Image'], history_code) == old_history, '首次恢复的年度工资签名不同')
        step('升级副本到0072，核对全部旧字段、工资及调休')
        upgrade_to(TARGET)
        after = probe(args.image, snapshot_code)
        comparison = {**after, 'tables':dict(after['tables'])}
        require(set(after['tables']) == set(before['tables']) | added, '实际新增表与迁移不同')
        for name in added:
            require(comparison['tables'].pop(name)['count'] == 0, '新表中出现了未经办理的数据')
        for part in ('indexes','constraints'):
            comparison[part] = [row for row in after[part] if row[0] not in added]
        final_types = column_types()
        widened = ('leave_record', 'leave_type')
        require(original_types[widened] == 'character varying(16)' and
                final_types[widened] == 'character varying(24)', '原假别编号字段长度不符')
        for column_key, value in original_types.items():
            if column_key != widened:
                require(final_types.get(column_key) == value, '原字段类型变化')
        for table, additions in new_fields.items():
            old = before['tables'][table]
            new = after['tables'][table]
            old_columns = {row[0] for row in old['columns']}
            require([c for c in new['columns'] if c[0] in old_columns] == old['columns'] and
                    {c[0] for c in new['columns']} == old_columns | set(additions), '新旧字段与预期不同')
            for col, data_type in additions.items():
                require(final_types[(table, col)] == data_type, '新增字段类型不同')
            require(all(re.fullmatch(r'[a-z_][a-z0-9_]*', c) for c in old_columns), '不支持的原字段名')
            cols = ','.join('"'+c+'"' for c in sorted(old_columns))
            rows = query(f'SELECT to_jsonb(q)::text FROM (SELECT {cols} FROM "{table}") q')
            actual_hash = hashlib.sha256(chr(10).join(sorted(rows)).encode()).hexdigest()
            require(len(rows) == new['count'] == old['count'] and actual_hash == old['sha256'],
                    '增加字段后的原有内容不同：'+table)
            comparison['tables'][table] = old
        ver = before['tables']['alembic_version']
        require(comparison['tables']['alembic_version']['columns'] == ver['columns'] and
                comparison['tables']['alembic_version']['count'] == ver['count'] == 1, '迁移标记范围不符')
        comparison['tables']['alembic_version'] = ver
        same(before, comparison)
        require(query("SELECT count(*) FROM leave_type WHERE balance_unit IS NOT NULL OR balance_step IS NOT NULL "
                      "OR allow_overdraft IS DISTINCT FROM false OR overdraft_limit IS DISTINCT FROM 0 "
                      "OR comp_expiry_mode IS NOT NULL OR comp_expiry_month IS NOT NULL "
                      "OR comp_expiry_anchor_year IS NOT NULL") == ['0'], '旧假别出现未经指定的余额设置')
        require(query("SELECT count(*) FROM payroll_detail WHERE salary_rate_basis IS NOT NULL "
                      "OR insurance_basis IS NOT NULL") == ['0'], '旧工资出现未经办理的新依据')
        require(probe(args.image, history_code) == old_history, '原年度工资签名或读取结果不同')
        credit_constraints = {i[1]:i[2] for i in after['constraints'] if i[0]=='overtime_leave_credit'}
        credit_indexes = {i[1]:i[2] for i in after['indexes'] if i[0]=='overtime_leave_credit'}
        first = credit_indexes.get('uq_ot_leave_credit_first','')
        require('UNIQUE INDEX' in first and 'previous_id IS NULL' in first and
                'UNIQUE (previous_id)' in credit_constraints.values(), '同一日调休或更正缺少防重复限制')
        counts = {k:before['tables'][k]['count'] for k in
                  ('payroll_detail','payroll_task','leave_type','leave_quota','leave_record')}
        counts['locked_payroll_tasks'] = int(query("SELECT count(*) FROM payroll_task WHERE status='locked'")[0])
        counts['comp_leave_types'] = int(query("SELECT count(*) FROM leave_type WHERE special_kind='compensatory'")[0])
        counts['comp_leave_quotas'] = int(query("SELECT count(*) FROM leave_quota q JOIN leave_type l "
                                               "ON q.leave_type=l.key WHERE l.special_kind='compensatory'")[0])
        report.update(copy_upgrade_passed=True, original_tables=len(before['tables']),
                      original_rows=sum(t['count'] for t in before['tables'].values()),
                      original_fields_rows_constraints_indexes_and_payroll_preserved=True,
                      original_payroll_signatures_verified=True, original_scope_counts=counts,
                      added_tables_empty=sorted(added), new_columns_verified=9,
                      old_comp_limits_and_wages_preserved=True, credit_uniqueness_verified=True,
                      widened_leave_type_key_verified=True)
        step('在第二个临时库用原版本恢复同一份备份，核对完整回退结果')
        require(digest(output/'fresh-source.dump') == report['backup_sha256'], '备份摘要变化')
        run(['docker','exec',pg,'createdb','-U','restorecheck','rollbackcheck'])
        with (output/'fresh-source.dump').open('rb') as archive:
            subprocess.run(['docker','exec','-i',pg,'pg_restore','--exit-on-error','--no-owner','--no-acl',
                            '-U','restorecheck','-d','rollbackcheck'],stdin=archive,stdout=log,stderr=log,
                           check=True,timeout=180)
        require(query('SELECT version_num FROM alembic_version','rollbackcheck') == [expected], '回退库版本不符')
        rollback_values = dict(values, DATABASE_URL=values['DATABASE_URL'].rsplit('/',1)[0]+'/rollbackcheck')
        env_path.write_text(''.join(k+'='+v+chr(10) for k,v in rollback_values.items()))
        same(before,probe(source_api['Image'],snapshot_code))
        require(probe(source_api['Image'],history_code) == old_history, '回退恢复后旧工资签名不同')
        report['independent_restore_on_source_revision_verified'] = True
    except BaseException as exc:
        error=exc; report['error_type']=type(exc).__name__
        import traceback
        report['failed_check_lines'] = [f.lineno for f in traceback.extract_tb(exc.__traceback__)
                                        if Path(f.filename).resolve() == Path(__file__).resolve()]
        report['error_reason']=str(exc) if isinstance(exc,CheckError) else '本步骤未完成，详情仅保存在服务器受保护目录'
    finally:
        clean=True
        try:helper.stop_export(exporter)
        except Exception:clean=False
        for name in readers|{pg}:
            try:
                info=exists('container',name)
                if info is not None:
                    require((info['Config'].get('Labels') or {}).get(LABEL)==key,'不能清理其他任务的容器')
                    run(['docker','rm','-f',info['Id']]); require(exists('container',name) is None,'临时容器仍存在')
            except Exception:clean=False
        try:
            info=exists('network',network)
            if info is not None:
                require((info.get('Labels') or {}).get(LABEL)==key,'不能清理其他任务的网络')
                run(['docker','network','rm',network]); require(exists('network',network) is None,'临时网络仍存在')
        except Exception:clean=False
        for file in (env_path,pg_env_path):
            try:file.unlink(missing_ok=True)
            except Exception:clean=False
        try:
            require(before is not None,'没有已核对的原快照'); source_unchanged()
            report['source_rows_fields_and_running_containers_unchanged']=True
        except Exception:report['source_rows_fields_and_running_containers_unchanged']=False
        try:
            require(source_pg is not None,'没有已核对的来源库')
            sql="SELECT count(*) FROM pg_stat_activity WHERE application_name IN ('"+key+"','"+key+"-dump') AND pid<>pg_backend_pid()"
            count=run(['docker','exec','-e','PGOPTIONS=-c default_transaction_read_only=on -c statement_timeout=5000',source_pg['Id'],
                'sh','-ec','exec psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atqc "$1"','sh',sql]).strip()
            report['source_read_connections_cleared']=count==b'0'; clean &= report['source_read_connections_cleared']
        except Exception:
            report['source_read_connections_cleared']=False; clean=False
        report['temporary_resources_cleaned']=clean
        try:report['source_manifest_unchanged']=digest(manifest_path)==args.manifest_sha256
        except Exception:report['source_manifest_unchanged']=False
        report['status']='PASS' if error is None and clean and report['source_rows_fields_and_running_containers_unchanged'] and report['source_manifest_unchanged'] else 'NEEDS-FIX'
        save(output/'verification.json',report); log.close()
    print(json.dumps(report,ensure_ascii=False))
    return 0 if report['status']=='PASS' else 1


if __name__=='__main__':
    raise SystemExit(main())
