from pathlib import Path
import json,subprocess
root=Path('/opt/hrms-release-backups/field-auto-form-9e7b31b-20261130-r9')
p=root/'native-r9-safari-20261130'
before=json.loads((p/'before.private.json').read_text())
credentials=json.loads((root/'native-fixture-private/login.private.json').read_text())
prefix=(p/'snapshot-helper.py').read_text().split('async def main():')[0]
body='''async def main():
 assert get_settings().DATABASE_URL.endswith('/mk_select_demo')
 base='http://api:8000'
 async with AsyncClient(base_url=base,headers={'Origin':base},timeout=60) as c:
  r=await c.post('/api/v1/auth/login',json={'username':LOGIN['username'],'password':LOGIN['password']});assert r.status_code==200
  c.headers['X-CSRF-Token']=c.cookies['csrf_token']
  r=await c.put(f"/api/v1/hr/employees/{LOGIN['employee_id']}/profile",json={'gender':ORIGINAL_GENDER});assert r.status_code==200
  await c.post('/api/v1/auth/logout',json={})
 print(json.dumps(dict(snapshot=await snapshot(),profile=await raw_profile(LOGIN['employee_id'])),default=str))
 await get_engine().dispose()
asyncio.run(main())
'''
# 私密登录资料仅经标准输入传入，不写入可提交的帮助脚本、命令行或日志。
code=prefix+'LOGIN='+repr(credentials)+'\nORIGINAL_GENDER='+repr(before['profile']['gender'])+'\n'+body
with (p/'restored.private.json').open('x') as out:
 subprocess.run(['docker','exec','-i','mk-select-demo-api','python','-'],input=code,text=True,stdout=out,check=True)
after=json.loads((p/'restored.private.json').read_text())
assert {k:v for k,v in before['profile'].items() if k!='updated_at'}=={k:v for k,v in after['profile'].items() if k!='updated_at'}
assert [n for n in before['snapshot'] if before['snapshot'][n]!=after['snapshot'][n]]==['personnel_profile']
report=dict(status='PASS',scope='SYNTHETIC_FIXTURE_RESTORE_VIA_NORMAL_API',original_profile_values_restored=True,only_profile_update_timestamp_may_change=True,other_tables_unchanged=105,login_timestamps_excluded=True,formal_not_changed=True)
(p/'restoration-verification.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report))
