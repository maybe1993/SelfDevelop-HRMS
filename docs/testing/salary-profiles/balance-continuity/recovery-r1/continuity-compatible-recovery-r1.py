from pathlib import Path
import subprocess,json,time,urllib.request,urllib.error,traceback,hashlib,os
os.umask(0o077)
p=Path('/opt/hrms-release-backups/balance-continuity-api-dd9f3fe-20261130-r1');out=p/'compatible-recovery-r1';out.mkdir(mode=0o700)
read=lambda cmd:subprocess.check_output(cmd,text=True).strip()
load=lambda file:json.loads(file.read_text())
w=p.parent/'balance-continuity-web-dd9f3fe-20261130-r1';web=load(w/'web-tests.json');api=load(p/'api-audit.json')['image'];assert web['status']=='PASS' and web['specific_tests']==52
assert load(p/'api-foundation-verification.json')['tests_each_mode']==[97,97]
creds=load(p.parent/'field-auto-form-9e7b31b-20261130-r9/native-fixture-private/login.private.json')
probe_code='''import asyncio,json
from httpx import AsyncClient
payload=PAYLOAD
async def main():
 base='http://api:8000'
 async with AsyncClient(base_url=base,headers={'Origin':base},cookies=payload.get('cookies',{}),timeout=30) as c:
  if payload['mode']=='login':
   r=await c.post('/api/v1/auth/login',json={'username':payload['username'],'password':payload['password']});assert r.status_code==200 and not r.json()['must_change_password']
  c.headers['X-CSRF-Token']=c.cookies['csrf_token']
  if payload['mode']=='logout':
   r=await c.post('/api/v1/auth/logout',json={});assert r.status_code==200;print(json.dumps({'logout':True}));return
  r=await c.get('/api/v1/auth/me');assert r.status_code==200 and r.json()['field_visibility']=={} and not r.json()['is_super']
  assert r.json()['employee_id']==payload['employee_id']
  r=await c.get('/api/v1/hr/employees/'+str(payload['employee_id']));assert r.status_code==200;d=r.json();assert d['hire_date']=='***' and all(d['profile'][n]=='***' for n in ['phone','id_card_masked','email','birth_date','remark','previous_employer'])
  r=await c.get('/api/v1/employees?page_size=200');assert r.status_code==200 and r.json()['total']==1 and r.json()['items'][0]['id']==payload['employee_id']
  print(json.dumps({'cookies':dict(c.cookies),'hidden_fields_verified':True,'self_scope_verified':True}))
asyncio.run(main())'''
def probe(payload):
 code=probe_code.replace('PAYLOAD',repr(payload));r=subprocess.run(['docker','run','-i','--rm','--pull=never','--network','mk-select-demo-net','--read-only','--tmpfs','/tmp:rw,nosuid,size=32m','--cpus','.25','--memory','256m','--entrypoint','python',api,'-'],input=code,text=True,capture_output=True)
 if r.returncode:
  (out/('probe-error-'+str(time.time_ns())+'.private.log')).write_text(r.stderr);raise RuntimeError('合成账号恢复核对未完成')
 return json.loads(r.stdout)
import ast
source_tree=ast.parse((p.parent/'annual-balance-api-4785fcd-20261130-r4/native-baseline-r2.py').read_text())
code=next(ast.literal_eval(n.value) for n in source_tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='code' for t in n.targets))
def snap():return json.loads(subprocess.check_output(['docker','exec','-i','mk-select-demo-api','python','-'],input=code.encode()))
def inspect(name):
 info=json.loads(read(['docker','inspect',name]))[0]
 return dict(image=info['Image'],started=info['State']['StartedAt'],running=info['State']['Running'],environment_sha256=hashlib.sha256(json.dumps(info['Config']['Env'],sort_keys=True).encode()).hexdigest())
def status():
 try:
  with urllib.request.urlopen('http://127.0.0.1:18091/readyz',timeout=5) as response:return response.status,json.loads(response.read())
 except urllib.error.HTTPError as exc:return exc.code,None
 except (urllib.error.URLError,TimeoutError):return 0,None
formal={k:inspect(k) for k in ['hrms-api-1','hrms-web-1','hrms-postgres-1','hrms-redis-1','hrms-nginx-1','new-api-for-dev']};components={k:inspect('mk-select-demo-'+k) for k in ['api','web']}
assert components['api']['image']==api and components['web']['image']==web['image'] and all(v['running'] for v in components.values())
entry_code,entry_body=status();assert entry_code==200 and entry_body['status']=='ok' and all(v=='ok' for v in entry_body['checks'].values())
report=dict(status='NEEDS-FIX',scope='SYNTHETIC_SAME_COMPATIBLE_COMPONENT_RECOVERY_ONLY',formal_not_changed=True,not_old_version_rollback=True,full_web_not_yet_passed=True,full_api_not_yet_passed=True)
log=(out/'operations.private.log').open('x');stopped=False
try:
 session=probe(dict(mode='login',**creds));before=snap();assert len(before)==109
 stopped=True;subprocess.run(['docker','stop','mk-select-demo-api','mk-select-demo-web'],check=True,stdout=log,stderr=log)
 failed,_=status();assert failed==0 or failed>=500
 subprocess.run(['docker','start','mk-select-demo-api','mk-select-demo-web'],check=True,stdout=log,stderr=log)
 for _ in range(60):
  code_status,body=status()
  if code_status==200 and body['status']=='ok' and all(v=='ok' for v in body['checks'].values()):break
  time.sleep(1)
 else:raise RuntimeError('合成服务恢复后仍未就绪')
 for name in ['mk-select-demo-proxy','mk-select-demo-direct']:subprocess.run(['docker','exec',name,'nginx','-s','reload'],check=True,stdout=log,stderr=log)
 current={k:inspect('mk-select-demo-'+k) for k in components}
 for k in components:
  assert current[k]['running'] and current[k]['image']==components[k]['image'] and current[k]['environment_sha256']==components[k]['environment_sha256'] and current[k]['started']!=components[k]['started']
 verified=probe(dict(mode='read',employee_id=creds['employee_id'],cookies=session['cookies']));assert verified['hidden_fields_verified'] and verified['self_scope_verified']
 probe(dict(mode='logout',employee_id=creds['employee_id'],cookies=session['cookies']))
 assert before==snap();assert formal=={k:inspect(k) for k in formal}
 report.update(status='PASS',stopped_entry_status=failed,recovered_entry_status=200,api_image=api,web_image=web['image'],both_actual_start_times_changed=True,component_images_and_environment_unchanged=True,tables_unchanged=109,login_timestamps_excluded=True,pre_restart_session_verified_after_restart=True,hidden_nonempty_personnel_fields_preserved=True,self_scope_preserved=True,no_database_downgrade=True)
except Exception as exc:
 (out/'error.private.log').write_text(traceback.format_exc());report['error_type']=type(exc).__name__
finally:
 if stopped:
  rescue=subprocess.run(['docker','start','mk-select-demo-api','mk-select-demo-web'],stdout=log,stderr=log)
  report['synthetic_components_running']=rescue.returncode==0 and all(inspect('mk-select-demo-'+k)['running'] for k in components)
  if not report['synthetic_components_running']:report['status']='NEEDS-FIX'
 log.close();(out/'verification.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report));raise SystemExit(0 if report['status']=='PASS' else 1)
