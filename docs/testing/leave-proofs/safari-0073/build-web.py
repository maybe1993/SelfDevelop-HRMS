from pathlib import Path
import json,hashlib,tarfile,subprocess,os,re
os.umask(0o077)
p=Path('/opt/hrms-release-backups/demo-proof-27f5b159-web-20261202-r1');p.chmod(0o700);src=p/'source';src.mkdir()
with tarfile.open(p/'source.tar.gz') as archive:
 assert all(not Path(n.name).is_absolute() and '..' not in Path(n.name).parts and (n.isfile() or n.isdir()) for n in archive.getmembers());archive.extractall(src)
for f in src.rglob('*'):f.chmod(0o755 if f.is_dir() else 0o644)
m=json.loads((p/'source-manifest.json').read_text());assert len(m['files'])==844
for n,h in m['files'].items():assert hashlib.sha256((src/n).read_bytes()).hexdigest()==h,n
builder='hrms-web-test:'+p.name
args=['--build-arg','SOURCE_REVISION='+m['revision'],'--build-arg','SOURCE_MANIFEST_SHA256='+hashlib.sha256((p/'source-manifest.json').read_bytes()).hexdigest()]
with (p/'web-build.log').open('x') as out:r=subprocess.run(['docker','build','--cpu-period','100000','--cpu-quota','50000','--memory','3g','--target','builder','--build-arg','NPM_REGISTRY=https://registry.npmjs.org',*args,'-f',str(src/'infra/docker/web.Dockerfile'),'-t',builder,str(src)],stdout=out,stderr=subprocess.STDOUT)
(p/'web-build.exit').write_text(str(r.returncode)+'\n')
if r.returncode:raise SystemExit(r.returncode)
with (p/'runtime-build.log').open('x') as out:subprocess.run(['docker','build','--network','none','--cpu-period','100000','--cpu-quota','50000','--memory','512m',*args,'--build-arg','TESTED_WEB_IMAGE='+builder,'-f',str(src/'infra/docker/web-tested.Dockerfile'),'-t','hrms-web:'+p.name,str(src)],check=True,stdout=out,stderr=subprocess.STDOUT)
with (p/'web-audit.json').open('x') as out:subprocess.run(['python3',str(src/'infra/scripts/audit-image.py'),'hrms-web:'+p.name,str(p/'source-manifest.json'),'web'],check=True,stdout=out)
print('Web build and source audit PASS',flush=True)
files=['src/test/leave-proof-review.test.tsx', 'src/test/hr-leave-employee-options.test.tsx', 'src/test/personal-leave-catalog.test.tsx', 'src/test/compensatory-leave-portal.test.tsx', 'src/test/leave-create-permission.test.tsx', 'src/test/schedule-employee-candidates.test.tsx', 'src/test/user-text.test.ts']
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
report=dict(status='PASS',scope='SAFARI_0073_WEB',candidate=p.name,completed_files=completed,total_tests=sum(completed.values()),builder_image=subprocess.check_output(['docker','image','inspect',builder,'--format','{{.Id}}'],text=True).strip(),runtime_image=json.loads((p/'web-audit.json').read_text())['image'],assets=built,source_files=844,source_fingerprints_checked_before_and_after=True,five_artifacts_equal=True,formal_unchanged=True,demo_unchanged=True,payroll_calculation_tested=False,not_full_regression=True)
(p/'web-tests.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report),flush=True)
