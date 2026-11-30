from pathlib import Path
import subprocess,json,hashlib
p=Path('/opt/hrms-release-backups/field-auto-form-9e7b31b-20261130-r9/native-r9-safari-20261130')
code=(p/'snapshot-helper.py').read_text()
with (p/'after-gender.private.json').open('x') as out:
 subprocess.run(['docker','exec','-i','mk-select-demo-api','python','-'],input=code,text=True,stdout=out,check=True)
a=json.loads((p/'before.private.json').read_text());b=json.loads((p/'after-gender.private.json').read_text())
assert len(a['snapshot'])==len(b['snapshot'])==106
changed=[n for n in a['snapshot'] if a['snapshot'][n]!=b['snapshot'][n]]
assert changed==['personnel_profile'],changed
assert b['profile']['gender']=='女'
assert {k:v for k,v in a['profile'].items() if k not in ['gender','updated_at']}=={k:v for k,v in b['profile'].items() if k not in ['gender','updated_at']}
report=dict(status='PASS',scope='R9_NATIVE_NEW_ACCOUNT_HIDDEN_PROFILE_AND_NON_SENSITIVE_WRITE_ONLY',native_gender_save_confirmed_by_database=True,all_other_profile_fields_preserved=True,unchanged_tables=105,total_tables=106,login_timestamps_excluded=True,formal_not_changed=True,fixture_gender_not_yet_restored=True)
(p/'gender-save-verification.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report))
