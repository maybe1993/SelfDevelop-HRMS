from pathlib import Path
import json,hashlib,tarfile,subprocess,os
os.umask(0o077)
p=Path('/opt/hrms-release-backups/balance-continuity-api-dd9f3fe-20261130-r1');p.chmod(0o700);src=p/'source';src.mkdir()
with tarfile.open(p/'source.tar.gz') as archive:
 assert all(not Path(n.name).is_absolute() and '..' not in Path(n.name).parts and not n.issym() and not n.islnk() for n in archive.getmembers())
 archive.extractall(src)
for f in src.rglob('*'):f.chmod(0o755 if f.is_dir() else 0o644)
m=json.loads((p/'source-manifest.json').read_text());base=p.parent/'employment-calendar-04b4fd4-20261130-r1';old=json.loads((base/'source-manifest.json').read_text())
assert len(m['files'])==571 and set(old['files'])<=set(m['files'])
for n,h in m['files'].items():assert hashlib.sha256((src/n).read_bytes()).hexdigest()==h,n
for n,h in old['files'].items():
 if n.startswith('apps/api/alembic') or n in ['apps/api/requirements.txt','apps/web/package.json','infra/docker/api.Dockerfile','infra/docker/web.Dockerfile','infra/docker/web-tested.Dockerfile']:
  assert m['files'][n]==h,n
image='hrms-api:'+p.name;baseimage='hrms-api:'+base.name
assert subprocess.check_output(['docker','image','inspect',baseimage,'--format','{{.Id}}'],text=True).strip()==json.loads((base/'api-audit.json').read_text())['image']
(p/'frozen-api.Dockerfile').write_text('FROM '+baseimage+'\nCOPY apps/api/app /app/app\nCOPY apps/api/alembic /app/alembic\nCOPY apps/api/alembic.ini /app/alembic.ini\nARG SOURCE_REVISION\nARG SOURCE_MANIFEST_SHA256\nLABEL org.opencontainers.image.revision=$SOURCE_REVISION io.hrms.source-manifest-sha256=$SOURCE_MANIFEST_SHA256\n')
args=['--build-arg','SOURCE_REVISION='+m['revision'],'--build-arg','SOURCE_MANIFEST_SHA256='+hashlib.sha256((p/'source-manifest.json').read_bytes()).hexdigest()]
with (p/'api-build.log').open('x') as out:subprocess.run(['docker','build','--network','none','--cpu-period','100000','--cpu-quota','50000','--memory','2g',*args,'-f',str(p/'frozen-api.Dockerfile'),'-t',image,str(src)],check=True,stdout=out,stderr=subprocess.STDOUT)
with (p/'api-audit.json').open('x') as out:subprocess.run(['python3',str(src/'infra/scripts/audit-image.py'),image,str(p/'source-manifest.json'),'api'],check=True,stdout=out)
print('API build and source audit PASS; no formal services changed',flush=True)
