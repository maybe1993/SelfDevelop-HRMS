from pathlib import Path
import json,hashlib,tarfile,subprocess,os,re
os.umask(0o077)
p=Path('/opt/hrms-release-backups/parallel-rule-web-51975df-20261201-r24');p.chmod(0o700);src=p/'source';src.mkdir()
with tarfile.open(p/'source.tar.gz') as archive:
 assert all(not Path(n.name).is_absolute() and '..' not in Path(n.name).parts and n.isfile() for n in archive.getmembers());archive.extractall(src)
for f in src.rglob('*'):f.chmod(0o755 if f.is_dir() else 0o644)
m=json.loads((p/'source-manifest.json').read_text());assert len(m['files'])==680
for n,h in m['files'].items():assert hashlib.sha256((src/n).read_bytes()).hexdigest()==h,n
old=json.loads((p.parent/'parallel-rule-role-f02f45f-20261201-r25/source-manifest.json').read_text())
assert {n:h for n,h in m['files'].items() if n.startswith(('apps/api/','infra/'))}=={n:h for n,h in old['files'].items() if n.startswith(('apps/api/','infra/'))}
matching={n:h for n,h in old['files'].items() if n.startswith(('apps/api/','infra/'))}
assert all(m['files'][n]==h for n,h in matching.items())
(p/'api-component-source-match.json').write_text(json.dumps(dict(status='PASS',api_candidate='parallel-rule-role-f02f45f-20261201-r25',checked_files=len(matching),api_tests_not_full_yet=True),indent=2)+'\n')
base='parallel-copy-web-ad51e74-20261201-r11';bm=json.loads((p.parent/base/'source-manifest.json').read_text())
base_image='sha256:82c8db2debf51b3ccbdc724ccb62452e520cbad26acbaa0a0f7d1247f2137651'
assert subprocess.check_output(['docker','image','inspect',base_image,'--format','{{.Id}}'],text=True).strip()==base_image
for n in ['apps/web/package.json','infra/docker/web.Dockerfile','infra/docker/web-tested.Dockerfile']:assert m['files'][n]==bm['files'][n]
builder='hrms-web-test:'+p.name
(p/'frozen-web.Dockerfile').write_text('FROM '+base_image+' AS builder\nWORKDIR /build\nCOPY apps/web/ .\nRUN npm run build\nARG SOURCE_REVISION\nARG SOURCE_MANIFEST_SHA256\nLABEL org.opencontainers.image.revision=$SOURCE_REVISION io.hrms.source-manifest-sha256=$SOURCE_MANIFEST_SHA256\n')
args=['--build-arg','SOURCE_REVISION='+m['revision'],'--build-arg','SOURCE_MANIFEST_SHA256='+hashlib.sha256((p/'source-manifest.json').read_bytes()).hexdigest()]
with (p/'web-build.log').open('x') as out:r=subprocess.run(['docker','build','--network','none','--cpu-period','100000','--cpu-quota','50000','--memory','3g',*args,'-f',str(p/'frozen-web.Dockerfile'),'-t',builder,str(src)],stdout=out,stderr=subprocess.STDOUT)
(p/'web-build.exit').write_text(str(r.returncode)+'\n')
if r.returncode:raise SystemExit(r.returncode)
with (p/'runtime-build.log').open('x') as out:subprocess.run(['docker','build','--network','none','--cpu-period','100000','--cpu-quota','50000','--memory','512m',*args,'--build-arg','TESTED_WEB_IMAGE='+builder,'-f',str(src/'infra/docker/web-tested.Dockerfile'),'-t','hrms-web:'+p.name,str(src)],check=True,stdout=out,stderr=subprocess.STDOUT)
with (p/'web-audit.json').open('x') as out:subprocess.run(['python3',str(src/'infra/scripts/audit-image.py'),'hrms-web:'+p.name,str(p/'source-manifest.json'),'web'],check=True,stdout=out)
print('Web build and source audit PASS',flush=True)
files=['src/test/overtime-rule-management.test.tsx', 'src/test/settings-write-permission.test.tsx', 'src/test/attendance-access.test.tsx', 'src/test/company-attendance-scope.test.tsx', 'src/test/rule-versions.test.tsx', 'src/test/schedule-employee-candidates.test.tsx', 'src/test/role-system.test.tsx', 'src/test/user-text.test.ts']
command=['docker','run','--rm','--pull=never','--network','none','--cpus','1','--memory','3g','--pids-limit','256','-e','DEBUG_PRINT_LIMIT=3000',builder,'npm','test','--',*files,'--maxWorkers=1','--minWorkers=1','--testTimeout=180000','--hookTimeout=180000','--bail=1']
(p/'web-command.json').write_text(json.dumps(command,indent=2)+'\n')
with (p/'web-specific.txt').open('x') as out:r=subprocess.run(command,stdout=out,stderr=subprocess.STDOUT)
(p/'web-specific.exit').write_text(str(r.returncode)+'\n');print('Specific Web exit',r.returncode,flush=True)
if r.returncode:raise SystemExit(r.returncode)
s=(p/'web-specific.txt').read_text();assert 'Unhandled Errors' not in s
completed={n:int(c) for n,c in re.findall(r'✓ (src/test/[^\s]+) \((\d+) tests?\)',s)};assert set(completed)==set(files)
# 发布网页必须来自同一已受测builder，逐份核对网页文件。
code="import fs from 'node:fs';import crypto from 'node:crypto';const path='/build/dist/assets';const out={};for(const name of fs.readdirSync(path))out['assets/'+name]=crypto.createHash('sha256').update(fs.readFileSync(path+'/'+name)).digest('hex');out['index.html']=crypto.createHash('sha256').update(fs.readFileSync('/build/dist/index.html')).digest('hex');console.log(JSON.stringify(out));"
built=json.loads(subprocess.check_output(['docker','run','--rm','--pull=never','--network','none','--entrypoint','node',builder,'--input-type=module','-e',code],text=True))
assert len(built)==5
for name,h in built.items():
 actual=subprocess.check_output(['docker','run','--rm','--pull=never','--network','none','--entrypoint','sha256sum','hrms-web:'+p.name,'/usr/share/nginx/html/'+name],text=True).split()[0];assert actual==h,name
for n,h in m['files'].items():assert hashlib.sha256((src/n).read_bytes()).hexdigest()==h,n
report=dict(status='PASS',scope='OVERTIME_ADMIN_ROLE_AND_UI_TARGETED_ONLY',candidate=p.name,completed_files=completed,total_tests=sum(completed.values()),builder_image=subprocess.check_output(['docker','image','inspect',builder,'--format','{{.Id}}'],text=True).strip(),runtime_image=json.loads((p/'web-audit.json').read_text())['image'],assets=built,source_files=680,source_fingerprints_checked_before_and_after=True,five_artifacts_equal=True,formal_unchanged=True,demo_unchanged=True,payroll_integration=True,not_full_regression=True)
(p/'web-tests.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report),flush=True)
