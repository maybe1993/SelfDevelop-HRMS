from pathlib import Path
import subprocess,json
p=Path('/opt/hrms-release-backups/field-auto-form-9e7b31b-20261130-r9/native-r9-safari-20261130')
p.mkdir(mode=0o700,exist_ok=True)
matches=list(Path('/opt/hrms-release-backups').glob('**/field-native-fixture-write-check.py'))
assert matches
code=matches[-1].read_text().split('async def main():')[0]
code+='''async def main():
 assert get_settings().DATABASE_URL.endswith('/mk_select_demo')
 async with get_engine().connect() as db:
  eid=await db.scalar(text('SELECT id FROM employee WHERE employee_no=:code'),{'code':'FIELD1130'})
 print(json.dumps(dict(snapshot=await snapshot(),profile=await raw_profile(eid)),default=str))
 await get_engine().dispose()
asyncio.run(main())
'''
(p/'snapshot-helper.py').write_text(code)
with (p/'before.private.json').open('x') as out:
 subprocess.run(['docker','exec','-i','mk-select-demo-api','python','-'],input=code,text=True,stdout=out,check=True)
v=json.loads((p/'before.private.json').read_text())
assert len(v['snapshot'])==106 and v['profile']['gender']=='男'
print(json.dumps({'status':'PASS','tables':106,'fixture_profile_recorded':True,'business_read_only':True}))
