from pathlib import Path
import json,hashlib,subprocess,tarfile,os
p=Path('/opt/hrms-release-backups/balance-continuity-web-dd9f3fe-20261130-r1');src=p/'source';m=json.loads((p/'source-manifest.json').read_text());assert len(m['files'])==571
os.umask(0o077);src.mkdir()
with tarfile.open(p/'source.tar.gz') as a:
 assert all(not Path(n.name).is_absolute() and '..' not in Path(n.name).parts and not n.issym() and not n.islnk() for n in a.getmembers());a.extractall(src)
for f in src.rglob('*'):f.chmod(0o755 if f.is_dir() else 0o644)
for n,h in m['files'].items():assert hashlib.sha256((src/n).read_bytes()).hexdigest()==h,n
old=json.loads((p.parent/'balance-continuity-api-dd9f3fe-20261130-r1/source-manifest.json').read_text())
is_api=lambda n:n.startswith(('apps/api/','infra/')) or n in ['.dockerignore','.env.example','.gitignore']
a={n:h for n,h in old['files'].items() if is_api(n)};b={n:h for n,h in m['files'].items() if is_api(n)};assert a==b
(p/'api-component-source-match.json').write_text(json.dumps(dict(status='PASS',scope='SOURCE_MATCH_ONLY',api_component='balance-continuity-api-dd9f3fe-20261130-r1',api_image=json.loads((p.parent/'balance-continuity-api-dd9f3fe-20261130-r1/api-audit.json').read_text())['image'],checked_inputs=len(a),not_a_new_api_test=True),indent=2)+'\n')
base='settings-final-684ce64-20261129-r5';basem=json.loads((p.parent/base/'source-manifest.json').read_text())
for n in ['apps/web/package.json','infra/docker/web.Dockerfile','infra/docker/web-tested.Dockerfile']:assert m['files'][n]==basem['files'][n],n
assert subprocess.check_output(['docker','image','inspect','hrms-web-test:'+base,'--format','{{.Id}}'],text=True).strip()==json.loads((p.parent/base/'web-tests.json').read_text())['builder_image']
(p/'frozen-web.Dockerfile').write_text('FROM hrms-web-test:'+base+' AS builder\nWORKDIR /build\nCOPY apps/web/ .\nRUN npm run build\nARG SOURCE_REVISION\nARG SOURCE_MANIFEST_SHA256\nLABEL org.opencontainers.image.revision=$SOURCE_REVISION io.hrms.source-manifest-sha256=$SOURCE_MANIFEST_SHA256\n')
args=['--build-arg','SOURCE_REVISION='+m['revision'],'--build-arg','SOURCE_MANIFEST_SHA256='+hashlib.sha256((p/'source-manifest.json').read_bytes()).hexdigest()]
builder='hrms-web-test:'+p.name
with (p/'web-build.log').open('x') as out:subprocess.run(['docker','build','--network','none','--cpu-period','100000','--cpu-quota','50000','--memory','3g',*args,'-f',str(p/'frozen-web.Dockerfile'),'-t',builder,str(src)],check=True,stdout=out,stderr=subprocess.STDOUT)
with (p/'web-runtime-build.log').open('x') as out:subprocess.run(['docker','build','--network','none','--cpu-period','100000','--cpu-quota','50000','--memory','512m',*args,'--build-arg','TESTED_WEB_IMAGE='+builder,'-f',str(src/'infra/docker/web-tested.Dockerfile'),'-t','hrms-web:'+p.name,str(src)],check=True,stdout=out,stderr=subprocess.STDOUT)
with (p/'web-audit.json').open('x') as out:subprocess.run(['python3',str(src/'infra/scripts/audit-image.py'),'hrms-web:'+p.name,str(p/'source-manifest.json'),'web'],check=True,stdout=out)
print('Web build and source audit PASS; API consumer candidate and formal services unchanged',flush=True)
