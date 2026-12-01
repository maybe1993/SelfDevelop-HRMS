from pathlib import Path
import hashlib,json,os,subprocess
p=Path('/opt/hrms-release-backups/payroll-original-restore-0059-20261201')
p.mkdir(mode=0o700)
base=p.parent/'parallel-payroll-files-5fb348b-20261201-r34'
proof=json.loads((base/'api-targeted-verification.json').read_bytes())
assert proof['status']=='PASS' and proof['tests_each_mode']==[43,43]
body=r"""import asyncio,hashlib,json,secrets,sys
from uuid import uuid4
from sqlalchemy import select
from app.core.db import get_sessionmaker,get_engine
from app.core.config import get_settings
from app.core.security import hash_password
from app.models.system import User
from app.models.payroll_source_document import PayrollSourceDocument
from app.services.payroll_source_documents import store_original,original_bytes
from tests.test_payroll_source_document_custody import wages
async def main():
 mode=sys.argv[1]
 assert get_settings().DATABASE_URL.rsplit('/',1)[1]==('isolated' if mode=='seed' else 'isolated_restored_originals')
 async with get_sessionmaker()() as db:
  if mode=='seed':
   user=User(username='synthetic-file-custodian',display_name='合成工资原件核对',password_hash=hash_password(secrets.token_urlsafe(32)),status='active')
   db.add(user);await db.flush()
   for kind in ['xls','xlsx','csv']:
    content=wages(kind)
    doc,replay=await store_original(db,filename='合成原件.'+kind,content=content,actor_id=user.id,request_key=uuid4())
    assert not replay and (await original_bytes(db,doc))==content
   await db.commit()
  docs=(await db.scalars(select(PayrollSourceDocument).order_by(PayrollSourceDocument.file_format))).all()
  assert len(docs)==3 and {d.file_format for d in docs}=={'xlsx','xls','csv'}
  entries=[]
  for doc in docs:
   content=await original_bytes(db,doc)
   entries.append([str(doc.id),doc.original_name,doc.file_format,str(doc.request_key),doc.created_by,doc.created_at.isoformat(),len(content),hashlib.sha256(content).hexdigest()])
  print(json.dumps(dict(proof='ORIGINAL_FILE_RESTORE',mode=mode,formats=sorted(d.file_format for d in docs),count=len(entries),fingerprint=hashlib.sha256(json.dumps(entries,ensure_ascii=False).encode()).hexdigest())))
 await get_engine().dispose()
asyncio.run(main())"""
script=(base/'source/infra/scripts/run-tests.sh').read_text().split('mode=development\n',1)[0]
import shlex
script+='mode=development\nrun_api alembic upgrade head\nrun_api python -c '+shlex.quote(body)+' seed\n'
script+="""docker exec "$pg" sh -ec 'pg_dump -U isolated -Fc isolated -f /tmp/payroll-originals.dump && createdb -U isolated isolated_restored_originals && pg_restore --exit-on-error --no-owner --no-acl -U isolated -d isolated_restored_originals /tmp/payroll-originals.dump'
"""
script+='run_api env DATABASE_URL=postgresql+asyncpg://isolated:isolated-test-only@isolated-db:5432/isolated_restored_originals python -c '+shlex.quote(body)+' verify\n'
(p/'run.sh').write_text(script)
with (p/'run.log').open('x') as out:r=subprocess.run(['bash',str(p/'run.sh')],env=dict(os.environ,DEPLOY_DIR=str(base/'source'),API_IMAGE=proof['image']),stdout=out,stderr=subprocess.STDOUT)
(p/'run.exit').write_text(str(r.returncode))
checks=[json.loads(l) for l in (p/'run.log').read_text(errors='replace').splitlines() if l.startswith('{"proof": "ORIGINAL_FILE_RESTORE"')]
if r.returncode:raise SystemExit(r.returncode)
assert len(checks)==2 and checks[0]['count']==3 and checks[0]['fingerprint']==checks[1]['fingerprint']
(p/'verification.json').write_text(json.dumps(dict(status='PASS',scope='SYNTHETIC_ORIGINAL_FILES_BACKUP_RESTORE',formats=checks[0]['formats'],restored_originals=3,original_bytes_names_ids_and_registrations_match=True,temporary_resources_cleaned=True,formal_and_demo_not_targeted=True,image=proof['image'],log_sha256=hashlib.sha256((p/'run.log').read_bytes()).hexdigest()),indent=2)+'\n')
