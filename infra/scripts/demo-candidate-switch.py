"""仅服务器独立实操：准备副本、保留旧容器切换、恢复旧容器；默认不执行。

prepare/activate/rollback 都须显式 --execute。本工具不调用compose，不构建镜像，
不打开新端口，不恢复/升级原库，不连接正式8080。所有原件留在受保护目录。
"""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import secrets
import select
import shutil
import subprocess
import sys
import time
from urllib.parse import quote, unquote, urlsplit
from uuid import uuid4

ROOT = Path('/opt/hrms-release-backups')
DEMO = Path('/opt/hrms-test-work/mk-select-demo')
NETWORK = 'mk-select-demo-net'
API, WEB, PG = ('mk-select-demo-' + x for x in ('api', 'web', 'pg'))
PROXIES = ('mk-select-demo-proxy', 'mk-select-demo-direct')
SOURCE_REVISION = '0055_annual_balance_events'
TARGET_REVISION = '0062_personnel_approval_effects'
DEPARTURE_REVISION = '0063_last_pay_date'
CONTRACT_REVISION = '0065_contract_manual_change'
CONTRACT_APPROVAL_REVISION = '0064_contract_approval_effect'
CONTRACT_TABLES = {'contract_approval_effect', 'contract_manual_change'}
LABEL = 'io.hrms.demo-switch'
R2_PREPARE_SHA = '60916318fe1c2cc093ded34ada900dcfa7a6dbbab760a001a9511e62e65cd3e6'
NEW_TABLES = {'payroll_annual_recovery', 'payroll_annual_recovery_event',
    'legacy_payroll_employee', 'legacy_payroll_employee_version', 'legacy_payroll_wage',
    'legacy_payroll_wage_version', 'payroll_annual_opening_review', 'payroll_source_blob',
    'payroll_source_document', 'training_reservation', 'legacy_payroll_document_link',
    'legacy_payroll_document_cell', 'personnel_approval_effect'}


class SwitchCheckError(ValueError):
    pass


def safe_error(exc):
    if isinstance(exc, SwitchCheckError): return str(exc)
    if isinstance(exc, (TimeoutError, subprocess.TimeoutExpired)): return '本步骤检查超时，请核对服务器受保护记录后重试'
    if isinstance(exc, subprocess.CalledProcessError): return '受控容器或内部检查命令未成功，详细记录仅保存在服务器'
    return '本步骤未完成，请根据错误类型核对服务器受保护记录'


def require(ok, message):
    if not ok:
        raise SwitchCheckError(message)


def sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def save(path, value):
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)


def protected(value):
    path = Path(value).resolve()
    require(path != ROOT and path.is_relative_to(ROOT), '资料须位于服务器受保护备份目录')
    return path


def environment(info):
    return dict(value.split('=', 1) for value in info['Config']['Env'])


def manifest(path):
    data = json.loads(path.read_text())
    require(re.fullmatch(r'[0-9a-f]{40}', data.get('revision', '')), '来源须有完整提交编号')
    require(isinstance(data.get('files'), dict) and data['files'], '源码清单为空')
    for name, digest in data['files'].items():
        p = PurePosixPath(name)
        require(not p.is_absolute() and '..' not in p.parts and p.as_posix() == name, '清单路径无效')
        require(re.fullmatch(r'[0-9a-f]{64}', digest or ''), '文件核对码无效')
        require(not any(x.startswith('._') or x == '.DS_Store' or x.endswith('.local.md') or x.startswith('.env') and x != '.env.example' for x in p.parts), '源码清单包含私密或临时文件')
    return data


def application_files(data):
    return {name: digest for name, digest in data['files'].items()
        if name.startswith(('apps/api/app/', 'apps/api/alembic/', 'infra/nginx/', 'infra/docker/'))
        or name in ('apps/api/alembic.ini', 'apps/api/requirements.txt', 'apps/api/constraints.txt')
        or name.startswith('apps/web/') and not any(part in ('test', '__tests__', 'node_modules', 'dist') for part in PurePosixPath(name).parts)
        and not name.endswith(('.test.ts', '.test.tsx', '.md', '.tsbuildinfo'))}


class Switch:
    def __init__(self, output, previous=None):
        self.output = output
        self.log = (output / 'operations.private.log').open('ab')
        self.path = output / 'state.private.json'
        self.state = json.loads(self.path.read_text()) if self.path.exists() else {}
        self.helper = None

        self.old_api, self.old_web, self.old_pg = API, WEB, PG
        self.old_entries = PROXIES
        self.source_revision, self.target_revision = SOURCE_REVISION, TARGET_REVISION
        self.old_network = NETWORK
        self.previous = None
        self.previous_dir = None
        previous = previous or self.state.get('previous_dir')
        if previous:
            self.previous_dir = protected(previous)
            prior = json.loads((self.previous_dir/'state.private.json').read_text())
            require(prior['phase'] == 'ACTIVE' and prior['target_revision'] in (TARGET_REVISION, DEPARTURE_REVISION),
                    '请选择当前已启用的独立实操版本')
            key = prior['key']
            require(re.fullmatch(r'mk-select-demo-next-[a-f0-9]{12}',key)
                    and all(prior[k] == key+suffix for k,suffix in
                        [('api','-api'),('web','-web'),('postgres','-pg'),('redis','-redis'),('network','-net')]),
                    '上一版实操服务名称不符')
            entries = prior['proxy_candidates']
            # 0063 的两个入口替换的是 0062 的代理，原记录的键也因此换成了 0062 的两个名字。
            if prior['target_revision'] == DEPARTURE_REVISION:
                grandparent = json.loads((protected(prior['previous_dir'])/'state.private.json').read_text())
                require(grandparent.get('target_revision') == TARGET_REVISION and
                        re.fullmatch(r'mk-select-demo-next-[a-f0-9]{12}', grandparent['key']), '原实操入口来源不符')
                proxy_keys = tuple(grandparent['key']+'-entry-'+str(i) for i in range(len(PROXIES)))
            else:
                proxy_keys = PROXIES
            require(set(entries) == set(proxy_keys) and
                    all(entries[n]['name'] == key+'-entry-'+str(i) for i,n in enumerate(proxy_keys)),
                    '上一版实操入口记录不符')
            self.prior_entries = tuple(entries[n] for n in proxy_keys)
            self.previous = prior
            self.old_api, self.old_web, self.old_pg = (prior[k] for k in ('api','web','postgres'))
            self.old_entries = tuple(spec['name'] for spec in self.prior_entries)
            self.old_network = prior['network']
            self.source_revision = prior['target_revision']
            self.target_revision = CONTRACT_REVISION if self.source_revision == DEPARTURE_REVISION else DEPARTURE_REVISION

    def upstream_pattern(self, kind, port):
        host = re.escape(self.old_api if kind == 'api' else self.old_web)
        if not self.previous:
            host = '(?:'+kind+'|'+host+')'
        return r'(?<![A-Za-z0-9_.-])'+host+':'+str(port)+r'\b'

    def run(self, args, *, data=None, timeout=180, check=True):
        return subprocess.run(args, input=data, stdout=subprocess.PIPE, stderr=self.log,
                              timeout=timeout, check=check).stdout

    def docker(self, *args, **kwargs):
        return self.run(['docker', *args], **kwargs)

    def inspect(self, name, kind='container'):
        return json.loads(self.docker(kind, 'inspect', name))[0]

    def optional_inspect(self, name, kind='container'):
        result = subprocess.run(['docker',kind,'inspect',name],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=20)
        if result.returncode == 0:
            return json.loads(result.stdout)[0]
        if result.returncode == 1 and any(x in result.stderr for x in (b'No such object',b'No such container',b'No such network',b'no such volume')):
            return None
        expected = f'Error response from daemon: {kind} {name} not found'
        if result.returncode == 1 and result.stderr.decode(errors='replace').strip() == expected:
            return None
        raise RuntimeError('不能确认本次资源是否仍然存在')

    def step(self, label):
        self.state['step'] = label
        save(self.path,self.state)

    def store(self, phase):
        self.state['phase'] = phase
        save(self.path, self.state)

    def helper_module(self):
        path = Path(__file__).with_name('verify-backup-restore.py')
        require(sha(path) == self.state['restore_helper_sha256'], '只读恢复助手已变化')
        spec = importlib.util.spec_from_file_location('demo_restore_reader', path)
        helper = importlib.util.module_from_spec(spec)
        sys.dont_write_bytecode = True
        spec.loader.exec_module(helper)
        self.helper = helper
        return helper

    def envfile(self, name, values):
        require(all('\n' not in v and '\r' not in v for v in values.values()), '配置含不可直接复制的换行')
        path = self.output / name
        path.write_text(''.join(key + '=' + value + '\n' for key, value in values.items()))
        os.chmod(path, 0o600)
        return path

    def readonly_run(self, image, entrypoint, arguments, *, network='none', env=None, data=None, memory='512m'):
        name = self.state['key']+'-reader-'+uuid4().hex[:8]
        self.state.setdefault('readers', []).append(name)
        self.store(self.state['phase'])
        args = ['run','--rm','--pull=never','--name',name,'--label',LABEL+'='+self.state['key'],
                '--network',network,'--read-only','--tmpfs','/tmp:rw,nosuid,size=64m',
                '--cpus','.25','--memory',memory,'--pids-limit','128','--cap-drop','ALL',
                '--security-opt','no-new-privileges']
        if env: args += ['--env-file',str(env)]
        try:
            return self.docker(*args,'-i','--entrypoint',entrypoint,image,*arguments,data=data)
        finally:
            info = self.optional_inspect(name)
            if info is not None:
                require((info['Config'].get('Labels') or {}).get(LABEL) == self.state['key'], '不能清理其他检查的读容器')
                self.docker('rm','-f',info['Id'])

    def probe(self, image, code, *, network, env=None):
        return json.loads(self.readonly_run(image,'python',['-'],network=network,env=env,data=code.encode()))

    def snapshot(self, *, source=False, projected=False):
        code = self.helper.SNAPSHOT_CODE
        if projected and self.target_revision == DEPARTURE_REVISION:
            needle = '    rows=(await connection.execute'
            require(code.count(needle) == 1, '原表核对助手不符')
            code = code.replace(needle, """    if name in ('employee','lifecycle_event'):
     assert columns[-1][:4] == ('last_pay_date','date','YES',None)
     assert sum(c[0]=='last_pay_date' for c in columns)==1
     assert await connection.scalar(text(f'SELECT count(*) FROM "{name}" WHERE last_pay_date IS NOT NULL')) == 0
     columns=columns[:-1]
     rows=(await connection.execute(text(f'SELECT (to_jsonb(t) - CAST(:col AS text))::text FROM "{name}" t'), {'col':'last_pay_date'})).scalars().all()
    else:
     rows=(await connection.execute""")
        elif projected and self.target_revision == TARGET_REVISION:
            needle = '    rows=(await connection.execute'
            require(code.count(needle) == 1, '原表核对助手接口不符')
            code = code.replace(needle,
                "    if name == 'training_plan':\n"
                "     assert columns[-1][:4] == ('approval_required','boolean','NO','false')\n"
                "     assert sum(c[0]=='approval_required' for c in columns)==1\n"
                "     assert await connection.scalar(text('SELECT count(*) FROM training_plan WHERE approval_required IS DISTINCT FROM false')) == 0\n"
                "     columns=columns[:-1]\n"
                "     rows=(await connection.execute(text(\"SELECT (to_jsonb(t) - 'approval_required')::text FROM training_plan t\"))).scalars().all()\n"
                "    else:\n     rows=(await connection.execute")
        return self.probe(self.state['original'][self.old_api]['Image'] if source else self.state['api_image'], code,
            network=self.old_network if source else self.state['network'],
            env=self.output / ('source.private.env' if source else 'candidate.private.env'))

    def equal(self, left, right):
        for section in ('tables', 'database_properties', 'constraints', 'indexes'):
            a, b = left[section], right[section]
            if section == 'constraints':
                a, b = (sorted([*r[:2], self.helper.canonical_constraint(r[2])] for r in x) for x in (a, b))
            require(a == b, '资料或结构不一致：' + section)

    def annual_history(self, image, network, env):
        code = '''import asyncio,json
from sqlalchemy import select,text
from app.core.db import get_sessionmaker
from app.models.annual_payment import AnnualPaymentPlan,AnnualPayrollRecord
from app.api.annual_payments import _verify
from app.services.annual_payment_ledger import history
async def main():
 async with get_sessionmaker()() as db:
  await db.execute(text('SET TRANSACTION READ ONLY'))
  plans=(await db.scalars(select(AnnualPaymentPlan).order_by(AnnualPaymentPlan.employee_id,AnnualPaymentPlan.year,AnnualPaymentPlan.version))).all()
  groups={}
  for row in plans:groups.setdefault((row.employee_id,row.year),[]).append(row)
  for rows in groups.values():_verify(rows)
  records=(await db.scalars(select(AnnualPayrollRecord))).all()
  pairs={(r.employee_id,int(r.period[:4])) for r in records}
  for eid,year in sorted(pairs):await history(db,eid,year)
  print(json.dumps(dict(plans=len(plans),groups=len(groups),records=len(records),histories=len(pairs),signatures_valid=True)))
asyncio.run(main())'''
        return self.probe(image, code, network=network, env=env)

    def verify_evidence(self):
        self.step('核对候选来源、镜像和专项结果')
        record_path = protected(self.state['evidence'])
        require(sha(record_path) == self.state['evidence_sha256'], '候选输入记录已变化')
        evidence = json.loads(record_path.read_text())
        api_manifest, web_manifest = (manifest(protected(evidence[k]['path'])) for k in ('api_manifest', 'web_manifest'))
        for key in ('api_manifest', 'web_manifest', 'api_tests', 'web_tests'):
            require(sha(protected(evidence[key]['path'])) == evidence[key]['sha256'], '候选来源或报告已变化：' + key)
        if self.target_revision == CONTRACT_REVISION:
            self.contract_upgrade_evidence(evidence, api_manifest)
        apps = application_files(api_manifest)
        require(apps and apps == application_files(web_manifest), '后台与网页不是同一份应用代码')
        require(any(n.startswith('apps/api/app/') for n in apps) and any(n.startswith('apps/web/src/') for n in apps), '应用来源不完整')
        for kind, data in (('api', api_manifest), ('web', web_manifest)):
            image = evidence[kind + '_image']
            require(re.fullmatch(r'sha256:[0-9a-f]{64}', image or ''), '须使用不可变的完整镜像编号')
            info = self.inspect(image, 'image')
            labels = info['Config'].get('Labels') or {}
            require(info['Id'] == image and labels.get('io.hrms.source-manifest-sha256') == evidence[kind + '_manifest']['sha256']
                    and labels.get('org.opencontainers.image.revision') == data['revision'], '镜像来源标记不符')
            for key, value in environment(info).items():
                require(not value or not (key in ('DATABASE_URL', 'REDIS_URL', 'ATTENDANCE_IMPORT_CLIENT_KEYS')
                    or any(x in key.upper() for x in ('PASSWORD', 'SECRET', 'TOKEN', 'API_KEY'))), '镜像含运行密钥')
        builder = evidence.get('web_builder','')
        require(re.fullmatch(r'sha256:[0-9a-f]{64}',builder), '网页构建镜像须使用完整编号')
        builder_info = self.inspect(builder,'image')
        require(builder_info['Id'] == builder, '网页构建镜像编号不符')
        for key, value in environment(builder_info).items():
            require(not value or not any(x in key.upper() for x in ('PASSWORD','SECRET','TOKEN','API_KEY')), '网页构建镜像含运行密钥')
        api = json.loads(protected(evidence['api_tests']['path']).read_text())
        web = json.loads(protected(evidence['web_tests']['path']).read_text())
        require(api.get('status') == 'PASS' and api.get('image') == evidence['api_image']
            and api.get('modes') == ['development','production'] and len(api.get('tests_each_mode', [])) == 2
            and all(type(n) is int and n > 0 for n in api['tests_each_mode'])
            and api['tests_each_mode'] == evidence['api_tests'].get('tests_each_mode')
            and api.get('source_fingerprints_checked_before_and_after') is True
            and api.get('temporary_resources_cleaned') is True, '后台两设置专项未按本镜像收尾')
        require(web.get('status') == 'PASS' and web.get('runtime_image') == evidence['web_image']
            and web.get('builder_image') == evidence['web_builder'] and web.get('total_tests', 0) > 0
            and web.get('total_tests') == evidence['web_tests'].get('total_tests')
            and web.get('source_fingerprints_checked_before_and_after') is True
            and web.get('five_artifacts_equal') is True and isinstance(web.get('assets'), dict), '网页专项或产物记录不符')
        expected = {'/app/' + n.removeprefix('apps/api/'): h for n, h in api_manifest['files'].items()
                    if n.startswith(('apps/api/app/', 'apps/api/alembic/')) or n == 'apps/api/alembic.ini'}
        code = """import pathlib,hashlib,json
actual={}
for root in ('/app/app','/app/alembic'):
 for p in pathlib.Path(root).rglob('*'):
  if '__pycache__' in p.parts or p.suffix=='.pyc':continue
  if p.is_symlink():raise ValueError('Unexpected symbolic link')
  if p.is_file():actual[str(p)]=hashlib.sha256(p.read_bytes()).hexdigest()
p=pathlib.Path('/app/alembic.ini');actual[str(p)]=hashlib.sha256(p.read_bytes()).hexdigest()
for p in pathlib.Path('/app').rglob('*'):
 if p.name.startswith('._') or p.name in ('.env','.DS_Store') or p.name.endswith('.local.md'):raise ValueError('Unexpected private file')
print(json.dumps(actual))"""
        require(self.probe(evidence['api_image'], code, network='none') == expected, '后台实际完整文件清单不符')
        web_files = {n.removeprefix('apps/web/'): h for n, h in web_manifest['files'].items() if n.startswith('apps/web/') and not n.endswith('.md')}
        node = """const fs=require('fs'),c=require('crypto'),p=require('path');const a={};
function walk(d){for(const x of fs.readdirSync(d,{withFileTypes:true})){
if(['node_modules','dist','.git'].includes(x.name)||x.name.endsWith('.md')||x.name.endsWith('.tsbuildinfo'))continue;
const f=p.join(d,x.name);if(x.isSymbolicLink())throw Error('Unexpected symbolic link');
if(x.isDirectory())walk(f);else if(x.isFile())a[f.slice('/build/'.length)]=c.createHash('sha256').update(fs.readFileSync(f)).digest('hex');}}
walk('/build');process.stdout.write(JSON.stringify(a));"""
        require(json.loads(self.readonly_run(evidence['web_builder'],'node',['-e',node],memory='256m')) == web_files, '网页构建源码不符')
        actual = {}
        for image, root in ((evidence['web_builder'], '/build/dist'), (evidence['web_image'], '/usr/share/nginx/html')):
            raw = self.readonly_run(image,'sh',['-c','find "$1" -type f -exec sha256sum {} +','sh',root],memory='128m').decode()
            files = {}
            for line in raw.splitlines():
                digest, name = line.split(None, 1)
                require(name.startswith(root + '/') and re.fullmatch(r'[0-9a-f]{64}', digest), '网页文件核对结果无效')
                files[name.removeprefix(root + '/')] = digest
            require(files and 'index.html' in files and files == web['assets'], '网页运行产物与已测产物不同')
            actual[image] = files
        self.state.update(api_image=evidence['api_image'], web_image=evidence['web_image'], web_builder=evidence['web_builder'],
                          artifact_files=web['assets'], api_tests_each_mode=api['tests_each_mode'], web_tests=web['total_tests'])
        return evidence

    def contract_upgrade_evidence(self, evidence, candidate):
        def checked(key):
            entry = evidence.get(key)
            require(isinstance(entry,dict) and entry.get('path') and entry.get('sha256'), '缺少合同升级核对资料：'+key)
            path = protected(entry['path'])
            require(sha(path) == entry['sha256'], '合同升级核对资料已变化：'+key)
            return json.loads(path.read_text())

        upgrade = checked('contract_upgrade')
        samples = checked('contract_old_samples')
        checked('contract_upgrade_manifest')
        prior_manifest = manifest(protected(evidence['contract_upgrade_manifest']['path']))
        digest = evidence['contract_upgrade_manifest']['sha256']
        require(upgrade.get('status') == samples.get('status') == 'PASS' and
                upgrade.get('scope') == 'FRESH_CURRENT_0063_COPY_TO_0064_AND_0065_ONLY' and
                samples.get('scope') == 'SYNTHETIC_OLD_CONTRACTS_ON_PRIOR_VERIFIED_BACKUP_COPY' and
                upgrade.get('source_revision') == samples.get('source_revision') == DEPARTURE_REVISION and
                upgrade.get('target_revision') == CONTRACT_REVISION and
                upgrade.get('source_manifest_sha256') == samples.get('source_manifest_sha256') == digest and
                upgrade.get('target_api_image') == samples.get('image') and
                re.fullmatch(r'sha256:[0-9a-f]{64}', str(samples.get('image'))) and
                upgrade.get('backup_sha256') == samples.get('source_archive_sha256') and
                re.fullmatch(r'[0-9a-f]{64}', str(samples.get('source_archive_sha256'))),
                '合同升级核对报告与旧合同样本不是同一受测来源')
        for field in ('backup_created_in_this_run','intermediate_0064_checked','copy_upgrade_passed',
                      'original_fields_rows_constraints_indexes_and_payroll_preserved','both_new_tables_empty',
                      'approval_history_sources_and_once_per_instance_verified','manual_history_retention_verified',
                      'source_rows_fields_and_running_containers_unchanged','source_read_connections_cleared',
                      'temporary_resources_cleaned','source_manifest_unchanged'):
            require(upgrade.get(field) is True, '合同升级副本核对不完整：'+field)
        require(upgrade.get('annual_history',{}).get('signatures_valid') is True and
                upgrade.get('contract_lookup_indexes_checked') == 3, '合同升级的原工资或查询设置尚未核对')
        for field in (CONTRACT_APPROVAL_REVISION+'_preserved', CONTRACT_REVISION+'_preserved',
                      'all_original_contract_fields_preserved','both_new_tables_empty',
                      'temporary_containers_removed','temporary_networks_removed'):
            require(samples.get(field) is True, '非空旧合同检查不完整：'+field)
        require(samples.get('old_contracts_checked',0) > 0 and samples.get('terminated',0)>0 and
                samples.get('open_ended',0)>0, '需有实际核对过的已解除和无固定期限旧合同')
        for revision in (CONTRACT_APPROVAL_REVISION, CONTRACT_REVISION):
            name = 'apps/api/alembic/versions/'+revision+'.py'
            require(name in prior_manifest['files'] and candidate['files'].get(name) == prior_manifest['files'][name],
                    '本次合同升级程序与已核对版本不同')

    def original_state(self, redis_name):
        self.step('核对原独立实操容器、代理配置和端口')
        names = (self.old_api, self.old_web, self.old_pg, redis_name, *self.old_entries)
        require(re.fullmatch(r'mk-select-demo-[A-Za-z0-9_.-]+', redis_name), '仅允许独立实操Redis')
        original = {name: self.inspect(name) for name in names}
        if self.previous:
            require(redis_name == self.previous['redis'], '原实操缓存不同')
            for number,name in enumerate(self.old_entries):
                spec = self.prior_entries[number]
                require(original[name]['Id'] == spec['id'] and original[name]['Image'] == spec['image'],
                        '原入口身份发生变化')
            for k in ('api','web','redis','postgres'):
                require(original[self.previous[k]]['Id'] == self.previous['candidate_ids'][k], '原实操服务身份发生变化')
        for name, info in original.items():
            network = NETWORK if name in self.old_entries else self.old_network
            require(info['State']['Running'] and network in info['NetworkSettings']['Networks'], '实操容器或网络不符：' + name)
        for name in (self.old_api, self.old_web, self.old_pg, redis_name):
            require(not original[name]['HostConfig'].get('PortBindings'), '后台、网页、库或缓存不得有对外端口')
        bindings = [binding['HostPort'] for name in self.old_entries for entries in
                    (original[name]['HostConfig'].get('PortBindings') or {}).values() for binding in entries or []]
        require(bindings and set(bindings) == {'18091'}, '两个原代理须保持18091；不能包含8080或其他端口')
        self.state['entry_urls'] = []
        for name in self.old_entries:
            own = [b for entries in original[name]['HostConfig']['PortBindings'].values() for b in entries or []]
            require(len(own) == 1 and own[0]['HostPort'] == '18091', '原代理绑定不符')
            host = own[0]['HostIp']
            require(host in ('127.0.0.1','172.24.6.73'), '原代理地址不同，须先核对再准备')
            self.state['entry_urls'].append('http://'+host+':18091')
        require(set(self.state['entry_urls']) == {'http://127.0.0.1:18091','http://172.24.6.73:18091'}, '独立实操内外入口不符')
        for name in self.old_entries:
            config = self.docker('exec', name, 'nginx', '-T').decode()
            require(re.search(self.upstream_pattern('api',8000), config)
                and re.search(self.upstream_pattern('web',80), config), '原代理不是已核对的实操API/Web别名，请先人工核对')
            self.state.setdefault('proxy_config_sha256', {})[name] = hashlib.sha256(config.encode()).hexdigest()
        api_env, pg_env = environment(original[self.old_api]), environment(original[self.old_pg])
        for key, container in (('DATABASE_URL', self.old_pg), ('REDIS_URL', redis_name)):
            url = urlsplit(api_env[key]); aliases = set(original[container]['NetworkSettings']['Networks'][self.old_network].get('Aliases') or []) | {container}
            require(url.hostname in aliases and url.port in (None, 5432 if container == self.old_pg else 6379), '实操配置与指定服务不符')
        require(unquote(urlsplit(api_env['DATABASE_URL']).path.lstrip('/')) == pg_env['POSTGRES_DB'], '原实操数据库名不符')
        require(unquote(urlsplit(api_env['DATABASE_URL']).username or '') == pg_env['POSTGRES_USER'], '原实操数据库用户不符')
        self.state['original'] = original
        self.envfile('source.private.env', api_env)
        return api_env, pg_env

    def create(self, name, image, *, network, env=None, aliases=(), volume=None, command=(), cpu='.25', memory='256m'):
        args = ['create','--pull=never','--name',name,'--label',LABEL+'='+self.state['key'],'--network',network,
                '--cpus',cpu,'--memory',memory,'--pids-limit','128','--restart','unless-stopped','--log-opt','max-size=10m','--log-opt','max-file=2']
        for alias in aliases: args += ['--network-alias', alias]
        if env: args += ['--env-file',str(env)]
        if volume: args += ['--mount','type=volume,src='+volume+',dst=/var/lib/postgresql/data']
        self.docker(*args,image,*command)
        self.docker('start',name)
        require(not self.inspect(name)['HostConfig'].get('PortBindings'), '候选不能开放端口')

    def ready(self, api_name, web_name):
        code = "import json,urllib.request;print(json.dumps(json.load(urllib.request.urlopen('http://127.0.0.1:8000/readyz',timeout=3))))"
        for _ in range(45):
            try:
                result = json.loads(self.docker('exec',api_name,'python','-c',code,timeout=8))
                if result.get('checks') == {'database':'ok','redis':'ok'}: break
            except (subprocess.SubprocessError, json.JSONDecodeError): pass
            time.sleep(1)
        else: raise TimeoutError('候选后台未就绪')
        index = self.docker('exec',web_name,'wget','-qO-','http://127.0.0.1/',timeout=10)
        require(hashlib.sha256(index).hexdigest() == self.state['artifact_files']['index.html'], '实际首页与已测产物不符')

    def source_unchanged(self):
        expected = json.loads((self.output/'source-fingerprints.private.json').read_text())
        self.equal(expected, self.snapshot(source=True))
        for name, old in self.state['original'].items():
            current = self.inspect(old['Id'])
            require(current['Image'] == old['Image'] and current['Config'] == old['Config']
                and current['HostConfig'] == old['HostConfig'], '原容器配置发生变化')
            if name not in self.old_entries:
                require(current['State']['Running'] and current['State']['StartedAt'] == old['State']['StartedAt'], '原后台、网页、数据库或缓存的运行状态变化')

    def prepare(self, evidence_path, evidence_sha, redis_name):
        self.state = {'previous_dir':str(self.previous_dir) if self.previous_dir else None, 'key':'mk-select-demo-next-'+uuid4().hex[:12], 'evidence':str(evidence_path),
            'evidence_sha256':evidence_sha, 'created_at':datetime.now(timezone.utc).isoformat(),
            'restore_helper_sha256':sha(Path(__file__).with_name('verify-backup-restore.py')),
            'script_sha256':sha(__file__), 'prepare_contract_version':2, 'source_revision':self.source_revision, 'target_revision':self.target_revision}
        self.store('PREPARING')
        self.verify_evidence(); self.helper_module()
        available = int(next(line.split()[1] for line in Path('/proc/meminfo').read_text().splitlines() if line.startswith('MemAvailable:')))
        require(available >= 1536*1024 and shutil.disk_usage(self.output).free >= 3*1024**3, '服务器当前空闲内存或磁盘不足，请先等现有检查收尾')
        api_env, pg_env = self.original_state(redis_name)
        self.external_ready()
        self.run(['curl','-fsS','--max-time','5','http://127.0.0.1:18091/'])
        self.state.update(network=self.state['key']+'-net', postgres=self.state['key']+'-pg', redis=self.state['key']+'-redis',
            api=self.state['key']+'-api', web=self.state['key']+'-web', volume=self.state['key']+'-data')
        self.store('BACKUP')
        self.step('导出当前实操库新备份并核对原资料')
        revision = self.docker('exec',self.old_pg,'sh','-ec','exec psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atqc "SELECT version_num FROM alembic_version"').decode().strip()
        require(revision == self.source_revision, '原实操库版本已变化，不能套用此切换方案')
        exporter = subprocess.Popen(['docker','exec','-i','-e','HOLD_SNAPSHOT=1',self.old_api,'python','-u','-c',self.helper.SNAPSHOT_CODE],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=self.log)
        try:
            require(select.select([exporter.stdout],[],[],60)[0], '新备份快照未就绪')
            before = json.loads(exporter.stdout.readline())
            require(re.fullmatch(r'[0-9A-Fa-f]+-[0-9A-Fa-f]+-[0-9]+',before['snapshot']), '新快照编号无效')
            require(datetime.fromisoformat(before['time_utc']) >= datetime.fromisoformat(self.state['created_at']), '不能采用本次开始前的快照')
            save(self.output/'source-fingerprints.private.json',before)
            with (self.output/'fresh-demo.dump').open('xb') as stream:
                subprocess.run(['docker','exec',self.old_pg,'sh','-ec','exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc --snapshot="$1"','sh',before['snapshot']],
                    stdout=stream,stderr=self.log,check=True,timeout=180)
        finally:
            self.helper.stop_export(exporter)
        require(exporter.returncode == 0 and (self.output/'fresh-demo.dump').stat().st_size > 0, '新备份未完整结束')
        self.state['backup_sha256'] = sha(self.output/'fresh-demo.dump')
        self.equal(before,self.snapshot(source=True))
        original_history = self.annual_history(self.state['original'][self.old_api]['Image'],self.old_network,self.output/'source.private.env')
        password, redis_password = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        pg_values = {k:v for k,v in pg_env.items() if k.startswith('POSTGRES_') or k in ('TZ','PGTZ','LANG','LC_ALL')}
        pg_values['POSTGRES_PASSWORD'] = password
        pg_values['POSTGRES_HOST_AUTH_METHOD'] = 'scram-sha-256'
        require(pg_env.get('PGDATA','/var/lib/postgresql/data') in ('/var/lib/postgresql/data','/var/lib/postgresql/data/pgdata'), '原数据库目录需另行核对')
        if 'PGDATA' in pg_env: pg_values['PGDATA'] = pg_env['PGDATA']
        pg_file = self.envfile('postgres.private.env',pg_values)
        redis_file = self.envfile('redis.private.env',{'REDIS_PASSWORD':redis_password})
        candidate_env = dict(api_env, DATABASE_URL='postgresql+asyncpg://'+quote(pg_env['POSTGRES_USER'],safe='')+':'+quote(password,safe='')+'@candidate-db:5432/'+quote(pg_env['POSTGRES_DB'],safe=''),
            REDIS_URL='redis://:'+quote(redis_password,safe='')+'@candidate-cache:6379/0',POSTGRES_PASSWORD=password,REDIS_PASSWORD=redis_password)
        candidate_file = self.envfile('candidate.private.env',candidate_env)
        self.docker('network','create','--internal','--label',LABEL+'='+self.state['key'],self.state['network'])
        self.docker('volume','create','--label',LABEL+'='+self.state['key'],self.state['volume'])
        self.create(self.state['postgres'],self.state['original'][self.old_pg]['Image'],network=self.state['network'],env=pg_file,
                    aliases=('candidate-db',),volume=self.state['volume'],memory='512m')
        for _ in range(45):
            try:
                self.docker('exec',self.state['postgres'],'sh','-ec','PGPASSWORD="$POSTGRES_PASSWORD" exec psql -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atqc "SELECT 1"',timeout=10)
                break
            except subprocess.SubprocessError: time.sleep(1)
        else: raise TimeoutError('副本数据库未就绪')
        self.step('恢复独立副本，核对恢复后原字段和记录')
        with (self.output/'fresh-demo.dump').open('rb') as stream:
            subprocess.run(['docker','exec','-i',self.state['postgres'],'sh','-ec','exec pg_restore --exit-on-error --no-owner --no-acl -U "$POSTGRES_USER" -d "$POSTGRES_DB"'],
                stdin=stream,stdout=self.log,stderr=self.log,check=True,timeout=180)
        self.equal(before,self.snapshot())
        self.step('仅升级新副本，核对原资料和年度签名')
        if self.target_revision == CONTRACT_REVISION:
            self.upgrade_copy(CONTRACT_APPROVAL_REVISION, candidate_file)
            self.check_contract_copy(before, self.snapshot(), intermediate=True)
            self.upgrade_copy(CONTRACT_REVISION, candidate_file)
            self.check_contract_copy(before, self.snapshot(), intermediate=False)
            self.state['contract_copy_and_new_tables_checked'] = True
        else:
            self.upgrade_copy(self.target_revision, candidate_file)
            self.check_previous_copy(before)
        require(self.annual_history(self.state['api_image'],self.state['network'],candidate_file) == original_history, '原年度工资与签名核对未通过')
        self.step('启动无外部端口的候选后台网页与独立缓存')
        self.create(self.state['redis'],self.state['original'][redis_name]['Image'],network=self.state['network'],env=redis_file,
            aliases=('candidate-cache',),memory='128m',command=('sh','-ec','exec redis-server --maxmemory 64mb --maxmemory-policy noeviction --appendonly no --requirepass "$REDIS_PASSWORD"'))
        self.create(self.state['api'],self.state['api_image'],network=self.state['network'],env=candidate_file,cpu='.5',memory='768m')
        self.create(self.state['web'],self.state['web_image'],network=self.state['network'],cpu='.125',memory='128m')
        self.ready(self.state['api'],self.state['web'])
        self.source_unchanged()
        self.state['candidate_ids'] = {k:self.inspect(self.state[k])['Id'] for k in ('api','web','postgres','redis')}
        self.store('READY_FOR_REVIEW')

    def upgrade_copy(self, revision, env_file):
        self.probe(self.state['api_image'], "import subprocess,json;subprocess.run(['alembic','upgrade',"+repr(revision)+"],check=True,stdout=subprocess.DEVNULL);print('{}')",
                   network=self.state['network'],env=env_file)
        actual = self.docker('exec',self.state['postgres'],'sh','-ec','exec psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atqc "SELECT version_num FROM alembic_version"').decode().strip()
        require(actual == revision, '副本版本不符')

    def check_previous_copy(self, before):
        after = self.snapshot(projected=True)
        new_tables = set() if self.previous else NEW_TABLES
        if self.previous:
            before = dict(before)
            for snap, expected in ((before,['regular','transfer']), (after,['regular','transfer','resign'])):
                matches = [r for r in snap['constraints'] if r[0]=='personnel_approval_effect' and 'business_type' in r[2]]
                require(len(matches)==1, '人事审批类型约束无法核对')
                if snap is after:
                    require(matches[0][1]=='ck_personnel_approval_effect_personnel_effect_kind', '新约束名称不符')
                expression = self.helper.canonical_constraint(matches[0][2])
                values = re.findall(r"'([^']*)'",expression)
                structure = re.sub(r"'[^']*'",'?',expression)
                structure = re.sub(r'::(?:character varying|text)(?:\[\])?', '',structure)
                require(values==expected and re.sub(r'[\s()]+','',structure)==
                    'CHECKbusiness_type=ANYARRAY['+','.join('?' for _ in expected)+']', '人事审批类型约束不符')
                snap['constraints'] = [r for r in snap['constraints'] if r not in matches]
        require(set(after['tables']) == set(before['tables']) | new_tables and not new_tables & set(before['tables']), '升级表范围不符')
        require(all(after['tables'][name]['count'] == 0 for name in new_tables), '新增业务表应为空')
        after['tables'] = {k:v for k,v in after['tables'].items() if k not in new_tables}
        require(after['tables']['alembic_version']['columns'] == before['tables']['alembic_version']['columns'], '迁移标记字段不符')
        require(after['tables']['alembic_version']['count'] == before['tables']['alembic_version']['count'] == 1, '迁移记录不符')
        after['tables']['alembic_version'] = before['tables']['alembic_version']
        for section in ('constraints','indexes'):
            after[section] = [row for row in after[section] if row[0] not in new_tables]
            if self.previous:
                continue
            added = [row for row in after[section] if row[:2] == ['payroll_annual_plan','uq_annual_plan_employee_year_id']]
            require(len(added) == 1 and ('UNIQUE (employee_id, year, id)' in added[0][2] if section == 'constraints' else '(employee_id, year, id)' in added[0][2]), '新增年度计划归属约束不符')
            after[section] = [row for row in after[section] if row not in added]
        self.equal(before,after)

    def check_contract_copy(self, before, after, *, intermediate):
        approval = 'contract_approval_effect'
        manual = 'contract_manual_change'
        added = {approval} if intermediate else CONTRACT_TABLES
        require(set(after['tables']) == set(before['tables'])|added and not set(before['tables']) & added,
                '合同升级新增表范围不符')
        require(all(after['tables'][name]['count']==0 for name in added), '新增合同办理记录应为空')
        original_tables = {k:v for k,v in after['tables'].items() if k not in added}
        prior, current = before['tables']['alembic_version'], original_tables['alembic_version']
        require(prior['columns']==current['columns'] and prior['count']==current['count']==1, '迁移标记结构或数量变化')
        original_tables['alembic_version'] = prior
        comparison = {**after, 'tables':original_tables}
        for part in ('constraints','indexes'):
            comparison[part] = [r for r in after[part] if r[0] not in added]
        self.equal(before,comparison)
        expected_columns = {
            approval:[('instance_id','integer','NO'),('employee_id','integer','NO'),('operation','character varying','NO'),
                      ('source_contract_id','integer','YES'),('result_contract_id','integer','NO'),
                      ('source_signature','character varying','NO'),('before_terms','json','YES'),('after_terms','json','NO'),
                      ('created_at','timestamp with time zone','NO')],
            manual:[('id','integer','NO'),('contract_id','integer','NO'),('operator_id','integer','NO'),
                    ('before_terms','json','NO'),('after_terms','json','NO'),('created_at','timestamp with time zone','NO')],
        }
        constraints = {}
        for table in added:
            require([tuple(row[:3]) for row in after['tables'][table]['columns']] == expected_columns[table],
                    '新增合同办理字段或必填范围不符：'+table)
            constraints[table] = [self.helper.canonical_constraint(r[2]) for r in after['constraints'] if r[0]==table]
        require(len(constraints[approval])==6 and 'PRIMARY KEY (instance_id)' in constraints[approval],
                '同一份审批应只留一条办理记录')
        references = [(approval,'instance_id','flow_instance'),(approval,'employee_id','employee'),
                      (approval,'source_contract_id','contract'),(approval,'result_contract_id','contract')]
        if not intermediate:
            require(len(constraints[manual])==3 and 'PRIMARY KEY (id)' in constraints[manual], '手工办理历史编号不符')
            references.extend([(manual,'contract_id','contract'),(manual,'operator_id','app_user')])
        for table,field,target in references:
            require(f'FOREIGN KEY ({field}) REFERENCES {target}(id) ON DELETE RESTRICT' in constraints[table],
                    '合同办理历史的来源和留存设置不符')
        kind = next((c for c in constraints[approval] if c.startswith('CHECK')), '')
        require(re.findall(r"'([^']*)'",kind)==['sign','renew','amend','terminate'], '合同办理类型约束不符')
        if not intermediate:
            indexes = {(table,name):definition for table,name,definition in after['indexes']}
            for table,idx,column in ((manual,'ix_contract_manual_change_contract_id','contract_id'),
                                     (approval,'ix_contract_approval_effect_source','source_contract_id'),
                                     (approval,'ix_contract_approval_effect_result','result_contract_id')):
                require(indexes.get((table,idx),'').endswith(' USING btree ('+column+')'),'合同办理查找设置不符')

    def check_original_proxies(self):
        for name in self.old_entries:
            info, old = self.inspect(name), self.state['original'][name]
            require(info['Id'] == old['Id'] and info['HostConfig'] == old['HostConfig'] and info['Config'] == old['Config'], '原代理配置或端口变化')
            conf = self.docker('exec',name,'nginx','-T')
            require(hashlib.sha256(conf).hexdigest() == self.state['proxy_config_sha256'][name], '原代理文本变化，不能自动改写')

    def prepare_proxy_copies(self):
        self.step('核对并复制两个原代理，仅调整候选副本的上游')
        self.check_original_proxies()
        # 只给候选API/Web接入唯一名称，不改变旧容器、旧别名或原代理文件。
        for key in ('api','web'):
            identity = self.state['candidate_ids'][key]
            info = self.inspect(identity)
            require((info['Config'].get('Labels') or {}).get(LABEL) == self.state['key'], '候选归属不符')
            if NETWORK not in info['NetworkSettings']['Networks']:
                self.docker('network','connect','--alias',self.state[key],NETWORK,identity)
        proxies = self.state.setdefault('proxy_candidates',{})
        for number, original_name in enumerate(self.old_entries):
            old = self.state['original'][original_name]
            require(old['Config']['Entrypoint'] == ['/docker-entrypoint.sh']
                and old['Config']['Cmd'] == ['nginx','-g','daemon off;'], '代理启动方式不是已核对版本')
            mounts = {r['Destination']:r for r in old['Mounts']}
            require(set(mounts) == {'/test-control','/etc/nginx/conf.d/default.conf'}
                and all(r['Type']=='bind' and not r['RW'] for r in mounts.values()), '原代理挂载范围不同，须先核对')
            control = Path(mounts['/test-control']['Source']).resolve()
            config_source = Path(mounts['/etc/nginx/conf.d/default.conf']['Source']).resolve()
            expected = DEMO/('nginx.conf' if number == 0 else 'nginx-direct-restricted.conf')
            if self.previous:
                spec = self.prior_entries[number]
                expected = self.previous_dir/('proxy-'+str(number)+'.private.conf')
                require(sha(expected) == spec['file_sha256'], '上一版实操代理配置发生变化')
            require(control == DEMO/'control' and config_source == expected, '原代理文件不属于已核对的实操目录')
            conf = self.docker('exec',original_name,'nginx','-T').decode()
            paths = re.findall(r'^# configuration file (.+):$',conf,re.MULTILINE)
            require(set(paths) == {'/etc/nginx/nginx.conf','/etc/nginx/mime.types','/etc/nginx/conf.d/default.conf'}
                and 'ssl_certificate' not in conf, '代理包含额外配置或证书，须先核对')
            original_base = self.docker('exec',original_name,'sha256sum','/etc/nginx/nginx.conf','/etc/nginx/mime.types')
            image_base = self.readonly_run(old['Image'],'sh',['-c','sha256sum /etc/nginx/nginx.conf /etc/nginx/mime.types'],memory='128m')
            require(original_base == image_base, '原代理基础配置不同于原镜像，须先核对，不能猜测复制')
            raw = self.docker('exec',original_name,'cat','/etc/nginx/conf.d/default.conf')
            text = raw.decode()
            text, api_count = re.subn(self.upstream_pattern('api',8000),self.state['api']+':8000',text)
            text, web_count = re.subn(self.upstream_pattern('web',80),self.state['web']+':80',text)
            require(api_count > 0 and web_count > 0, '原代理上游不能按已核对方式替换')
            file = self.output/('proxy-'+str(number)+'.private.conf')
            if file.exists(): require(file.read_bytes() == text.encode(), '本次代理副本已变化')
            else: file.write_bytes(text.encode()); os.chmod(file,0o600)
            # 除两类目标主机名外原文逐字保留，包括所有allow/deny、头部、监听及控制目录。
            name = self.state['key']+'-entry-'+str(number)
            bindings = old['HostConfig']['PortBindings']
            require(set(bindings) == {'80/tcp'} and len(bindings['80/tcp']) == 1, '原入口映射不同')
            binding = bindings['80/tcp'][0]
            proxies[original_name] = dict(name=name,image=old['Image'],file=str(file),file_sha256=sha(file),
                control=str(control),binding=binding,environment=str(self.envfile('proxy-'+str(number)+'.private.env',environment(old))))
            self.store(self.state['phase'])
            # 用同一镜像和只读挂载预检语法/DNS，无对外端口，原代理仍运行。
            reader = self.state['key']+'-proxy-check-'+str(number)
            self.state.setdefault('readers',[]).append(reader); self.store(self.state['phase'])
            try:
                self.docker('run','--rm','--pull=never','--name',reader,'--label',LABEL+'='+self.state['key'],
                    '--network',NETWORK,'--cpus','.125','--memory','128m','--pids-limit','64',
                    '--mount','type=bind,src='+str(file)+',dst=/etc/nginx/conf.d/default.conf,readonly',
                    '--mount','type=bind,src='+str(control)+',dst=/test-control,readonly',
                    '--entrypoint','nginx',old['Image'],'-t')
            finally:
                info = self.optional_inspect(reader)
                if info is not None:
                    require((info['Config'].get('Labels') or {}).get(LABEL) == self.state['key'], '预检容器归属不同')
                    self.docker('rm','-f',info['Id'])

    def start_proxy_copy(self, original_name):
        spec = self.state['proxy_candidates'][original_name]
        require(sha(spec['file']) == spec['file_sha256'], '代理副本文件已变化')
        old = self.optional_inspect(spec['name'])
        require(old is None, '本次新代理名称已存在，请核对，不覆盖')
        networks = self.state['original'][original_name]['NetworkSettings']['Networks']
        entry = 'mk-select-demo-entry'
        require(set(networks) == {NETWORK, entry} and self.inspect(NETWORK, 'network')['Internal']
                and not self.inspect(entry, 'network')['Internal'], '原实操入口网络已变化，请核对。')
        binding = spec['binding']
        self.docker('create','--pull=never','--name',spec['name'],'--label',LABEL+'='+self.state['key'],
            '--network',entry,'--network',NETWORK,'--cpus','.125','--memory','128m','--pids-limit','128',
            '--restart','unless-stopped','--log-opt','max-size=10m','--log-opt','max-file=2',
            '--env-file',spec['environment'],
            '--publish',binding['HostIp']+':'+binding['HostPort']+':80',
            '--mount','type=bind,src='+spec['file']+',dst=/etc/nginx/conf.d/default.conf,readonly',
            '--mount','type=bind,src='+spec['control']+',dst=/test-control,readonly',spec['image'])
        identity = self.inspect(spec['name'])['Id']
        spec['id'] = identity; self.store(self.state['phase'])
        self.docker('start',identity)
        actual = self.inspect(identity)
        require(actual['Image'] == spec['image'] and actual['HostConfig']['PortBindings'] == {'80/tcp':[binding]}, '新代理未保持原端口绑定')
        for key in ('api','web'):
            address = self.inspect(self.state['candidate_ids'][key])['NetworkSettings']['Networks'][NETWORK]['IPAddress']
            resolved = self.docker('exec',identity,'getent','hosts',self.state[key]).decode().splitlines()
            require(resolved and {r.split()[0] for r in resolved} == {address}, '新代理DNS不是本次候选')

    def original_drained(self):
        self.step('等待原代理在途请求结束，再核对原库')
        address = self.state['original'][self.old_api]['NetworkSettings']['Networks'][self.old_network]['IPAddress']
        code = """import asyncio,json
from sqlalchemy import text
from app.core.db import get_sessionmaker
async def main():
 async with get_sessionmaker()() as db:
  await db.execute(text('SET TRANSACTION READ ONLY'))
  n=await db.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE client_addr::text=:address AND state IS DISTINCT FROM 'idle' AND pid<>pg_backend_pid()"),{'address':ADDRESS})
  print(json.dumps({'active':n}))
asyncio.run(main())""".replace('ADDRESS',repr(address))
        for _ in range(15):
            result = self.probe(self.state['original'][self.old_api]['Image'],code,network=self.old_network,env=self.output/'source.private.env')
            if result['active'] == 0: return
            time.sleep(1)
        raise SwitchCheckError('原后台仍有在途数据库事务，入口已按原方案恢复，请稍后重新准备')

    def external_ready(self):
        self.step('核对18091回环可用和直接入口的既有来源限制')
        base = 'http://127.0.0.1:18091'
        for _ in range(45):
            try:
                response = json.loads(self.run(['curl','-fsS','--max-time','3',base+'/readyz'],timeout=5))
                if response.get('checks') == {'database':'ok','redis':'ok'}: break
            except (subprocess.SubprocessError,json.JSONDecodeError): pass
            time.sleep(1)
        else: raise SwitchCheckError('原18091回环入口未恢复就绪')
        self.run(['curl','-fsS','--max-time','3',base+'/'],timeout=5)
        direct = 'http://172.24.6.73:18091'
        for path in ('/','/readyz'):
            status = self.run(['curl','-sS','--max-time','3','-o','/dev/null','-w','%{http_code}',direct+path],timeout=5).decode().strip()
            require(status == '403', '直接入口对本机的原来源限制发生变化，请核对；不能自动开放')
        self.state['server_loopback_ready'] = True
        self.state['server_direct_expected_403'] = True
        self.state['public_safari_url'] = 'http://47.103.70.98:18091/'

    def activate(self):
        require(self.state['phase'] == 'READY_FOR_REVIEW', '仅就绪候选可切换')
        require(self.state.get('prepare_contract_version') == 2 and self.state['script_sha256'] in (sha(__file__),R2_PREPARE_SHA), '准备脚本不是本次已审阅版本')
        self.helper_module(); self.verify_evidence(); self.source_unchanged()
        self.ready(self.state['api'],self.state['web'])
        require(sha(self.output/'fresh-demo.dump') == self.state['backup_sha256'], '本次新备份已变化')
        if self.target_revision == CONTRACT_REVISION:
            require(self.state.get('script_sha256') == sha(__file__) and self.state.get('contract_copy_and_new_tables_checked') is True,
                    '请使用完成合同资料核对时的工具和候选副本')
            baseline = json.loads((self.output/'source-fingerprints.private.json').read_text())
            self.check_contract_copy(baseline, self.snapshot(), intermediate=False)
        self.prepare_proxy_copies()
        self.source_unchanged()
        self.store('CUTOVER_STARTED')
        try:
            self.step('仅暂停原两个入口代理，原后台网页库和别名保持')
            self.docker('stop',*self.old_entries)
            self.original_drained(); self.source_unchanged()
            self.step('用原地址端口启动新代理副本，原代理配置保持')
            for name in self.old_entries: self.start_proxy_copy(name)
            self.ready(self.state['api'],self.state['web']); self.external_ready()
            entry = self.run(['curl','-fsS','--max-time','5','http://127.0.0.1:18091/'])
            require(hashlib.sha256(entry).hexdigest() == self.state['artifact_files']['index.html'], '回环18091首页不是已测网页')
            # 切换窗口内原库若出现保存，恢复原入口，不能把旧副本当作最新实操库。
            self.source_unchanged()
            self.store('ACTIVE')
        except BaseException as exc:
            self.state.update(error_type=type(exc).__name__,error_reason=safe_error(exc),error_step=self.state.get('step'))
            self.store('CUTOVER_FAILED'); self.rollback(); raise

    def rollback(self):
        require(self.state['phase'] in ('ACTIVE','CUTOVER_STARTED','CUTOVER_FAILED','ROLLBACK_FAILED'), '此状态没有待恢复的入口切换')
        self.helper_module(); self.step('停止新入口代理，恢复原代理和原库入口')
        try:
            for spec in self.state.get('proxy_candidates',{}).values():
                info = self.optional_inspect(spec['name'])
                if info is not None:
                    require((info['Config'].get('Labels') or {}).get(LABEL) == self.state['key']
                        and info['Image'] == spec['image'], '新代理归属无法核对')
                    self.docker('stop',info['Id'])
            baseline = json.loads((self.output/'source-fingerprints.private.json').read_text())
            current = self.snapshot(source=True)
            require(set(current['tables']) == set(baseline['tables']), '原库表范围已变化，不能自动恢复旧程序')
            for name, table in baseline['tables'].items():
                require(current['tables'][name]['columns'] == table['columns'], '原库字段结构已变化')
            for section in ('constraints','indexes','database_properties'):
                require(current[section] == baseline[section], '原库结构已变化，不能自动回退')
            revision = self.docker('exec',self.old_pg,'sh','-ec','exec psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atqc "SELECT version_num FROM alembic_version"').decode().strip()
            require(revision == self.source_revision, '原库版本已变化，须人工核对')
            self.state['rollback_original_data_equals_backup'] = current['tables'] == baseline['tables']
            for name, old in self.state['original'].items():
                info = self.inspect(old['Id'])
                require(info['Name'] == old['Name'] and info['Image'] == old['Image'] and info['Config'] == old['Config']
                    and info['HostConfig'] == old['HostConfig'] and info['NetworkSettings']['Networks'].keys() == old['NetworkSettings']['Networks'].keys(), '原容器或网络配置变化')
            self.docker('start',*self.old_entries)
            self.check_original_proxies(); self.external_ready()
            if self.target_revision == CONTRACT_REVISION:
                homepage = self.run(['curl','-fsS','--max-time','5','http://127.0.0.1:18091/'])
                require(hashlib.sha256(homepage).hexdigest() == self.previous['artifact_files']['index.html'],
                        '回退后的实操首页与保留的0063版本不同')
            # 原后台网页从未停止；候选资料保留在原副本卷，不自动混回原库。
            self.docker('stop',*[self.state['candidate_ids'][k] for k in ('api','web','postgres','redis')])
            self.store('ROLLED_BACK')
        except BaseException as exc:
            self.state.update(rollback_error_type=type(exc).__name__,rollback_error_reason=safe_error(exc),rollback_error_step=self.state.get('step'))
            self.store('ROLLBACK_FAILED'); raise

    def cleanup_failed_prepare(self):
        clean = True
        names = [self.state[k] for k in ('api','web','redis','postgres') if k in self.state]
        for name in names + self.state.get('readers', []):
            try:
                info = self.optional_inspect(name)
                if info is not None:
                    require((info['Config'].get('Labels') or {}).get(LABEL) == self.state['key'], '禁止清理非本次资源')
                    self.docker('rm','-f',info['Id'])
                    require(self.optional_inspect(name) is None, '本次容器没有清理完')
            except Exception: clean = False
        for kind, key in (('volume','volume'),('network','network')):
            if key not in self.state: continue
            try:
                info = self.optional_inspect(self.state[key],kind)
                if info is not None:
                    require((info.get('Labels') or {}).get(LABEL) == self.state['key'], '禁止清理非本次资源')
                    self.docker(kind,'rm',self.state[key])
                    require(self.optional_inspect(self.state[key],kind) is None, '本次资源没有清理完')
            except Exception: clean = False
        self.state['failed_prepare_resources_cleaned'] = clean
        self.store('PREPARE_FAILED')

    def public_report(self):
        phase = self.state.get('phase','PREPARE_FAILED')
        return {'status':phase,'scope':'ISOLATED_DEMO_18091_ONLY','target_revision':self.target_revision,
            'api_image':self.state.get('api_image'),'web_image':self.state.get('web_image'),
            'source_revision':self.source_revision,'contract_copy_and_new_tables_checked':self.state.get('contract_copy_and_new_tables_checked'),
            'backup_sha256':self.state.get('backup_sha256'),'api_tests_each_mode':self.state.get('api_tests_each_mode'),
            'web_tests':self.state.get('web_tests'),'original_containers_and_database_retained':True,
            'no_formal_operations':True,'no_additional_published_endpoints':True,
            'original_addresses_and_ports_reused':True,'not_safari_or_company_acceptance':True,
            'public_safari_url':self.state.get('public_safari_url'),'public_safari_check_performed':False,
            'server_loopback_ready':self.state.get('server_loopback_ready'),'server_direct_expected_403':self.state.get('server_direct_expected_403'),
            'activation_supported':True,'activation_strategy':'PROXY_COPIES_KEEP_ORIGINAL_API_WEB',
            'step':self.state.get('step'),'error_step':self.state.get('error_step'),
            'error_type':self.state.get('error_type'),'error_reason':self.state.get('error_reason'),
            'rollback_error_type':self.state.get('rollback_error_type'),'rollback_error_reason':self.state.get('rollback_error_reason'),
            'rollback_error_step':self.state.get('rollback_error_step'),
            'rollback_original_data_equals_backup':self.state.get('rollback_original_data_equals_backup'),
            'failed_prepare_resources_cleaned':self.state.get('failed_prepare_resources_cleaned')}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('prepare','activate','rollback'))
    parser.add_argument('--state',required=True,help='服务器新目录；prepare不得复用旧目录')
    parser.add_argument('--execute',action='store_true',help='审阅后由主负责人在服务器显式执行')
    parser.add_argument('--evidence',help='prepare必填：去敏候选输入JSON，含来源、镜像和实际专项报告')
    parser.add_argument('--evidence-sha256',help='prepare必填：独立核定的输入JSON摘要')
    parser.add_argument('--previous-state',help='从正在使用的0062或0063实操库准备新版时，指定它的原发布目录')
    parser.add_argument('--source-redis',help='prepare必填：当前mk-select-demo-前缀Redis容器名，不能猜测')
    args = parser.parse_args()
    if not args.execute:
        raise SystemExit('本脚本当前仅准备，审阅后须显式--execute；未执行任何Docker操作')
    require(platform.system() == 'Linux' and Path('/opt/hrms-release-backups').is_dir() and DEMO.is_dir(), '仅允许现有服务器独立实操环境')
    os.umask(0o077)
    output = protected(args.state)
    if args.action == 'prepare':
        require(not output.exists(), '新备份/候选目录已存在，请使用新目录')
        require(args.evidence and args.evidence_sha256 and args.source_redis, 'prepare缺少已核对输入')
        evidence = protected(args.evidence)
        require(sha(evidence) == args.evidence_sha256, '候选输入摘要不符')
        output.mkdir(mode=0o700)
    else:
        require(output.is_dir() and (output/'state.private.json').is_file(), '没有可核对的实操切换记录')
    with (DEMO/'candidate-switch.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        require(args.action == 'prepare' or not args.previous_state, '继续原切换须沿用已登记的实操库')
        switch = Switch(output, args.previous_state)
        try:
            if args.action == 'prepare': switch.prepare(evidence,args.evidence_sha256,args.source_redis)
            elif args.action == 'activate': switch.activate()
            else: switch.rollback()
        except BaseException as exc:
            if not switch.state.get('error_type'):
                switch.state.update(error_type=type(exc).__name__,error_reason=safe_error(exc),error_step=switch.state.get('step'))
            if args.action == 'prepare': switch.cleanup_failed_prepare()
            elif args.action == 'activate' and switch.state.get('phase') == 'READY_FOR_REVIEW': switch.store('ACTIVATE_BLOCKED')
            save(output/'verification.json',switch.public_report())
            raise SystemExit('本次步骤未完成，已保留服务器受保护记录；请核对状态再继续。') from None
        finally:
            switch.log.close()
        report = switch.public_report(); save(output/'verification.json',report)
        print(json.dumps(report,ensure_ascii=False))


if __name__ == '__main__':
    main()
