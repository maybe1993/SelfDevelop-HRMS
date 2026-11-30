from pathlib import Path
import json
p=Path('/opt/hrms-release-backups/field-auto-form-9e7b31b-20261130-r9/native-r9-safari-20261130')
a=json.loads((p/'before.private.json').read_text());b=json.loads((p/'after-gender.private.json').read_text())
assert len(a['snapshot'])==len(b['snapshot'])==106
assert [n for n in a['snapshot'] if a['snapshot'][n]!=b['snapshot'][n]]==['personnel_profile']
assert b['profile']['gender']=='female'
assert {k:v for k,v in a['profile'].items() if k not in ['gender','updated_at']}=={k:v for k,v in b['profile'].items() if k not in ['gender','updated_at']}
report=dict(status='PASS',scope='R9_NATIVE_NEW_ACCOUNT_HIDDEN_PROFILE_AND_NON_SENSITIVE_WRITE_ONLY',native_gender_save_confirmed_by_database=True,all_other_profile_fields_preserved=True,unchanged_tables=105,total_tables=106,login_timestamps_excluded=True,formal_not_changed=True,fixture_gender_not_yet_restored=True)
(p/'gender-save-verification-r2.json').write_text(json.dumps(report,indent=2)+'\n')
(p/'comparison-r1-failure-summary.json').write_text(json.dumps(dict(status='FAIL',scope='COMPARISON_ENUM_PREPARATION_ONLY',reason='Expected display label instead of stored female enum',application_save_succeeded=True,original_private_snapshots_preserved=True),indent=2)+'\n')
print(json.dumps(report))
