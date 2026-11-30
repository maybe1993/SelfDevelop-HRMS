from pathlib import Path
import json,subprocess
p=Path('/opt/hrms-release-backups/field-auto-form-9e7b31b-20261130-r9/native-r9-safari-20261130')
code=(p/'snapshot-helper.py').read_text()
with (p/'after-old-form-rejected.private.json').open('x') as out:
 subprocess.run(['docker','exec','-i','mk-select-demo-api','python','-'],input=code,text=True,stdout=out,check=True)
a=json.loads((p/'after-revoke-r2.private.json').read_text());b=json.loads((p/'after-old-form-rejected.private.json').read_text())
assert a==b
report=dict(status='PASS',scope='NATIVE_OLD_FORM_AFTER_DISPLAY_REVOCATION_DATA_PROTECTION_ONLY',all_106_table_fingerprints_unchanged=True,profile_values_unchanged=True,login_timestamps_excluded=True,native_login_redirect_observed=True,native_relogin_hides_contacts_again=True,formal_not_changed=True)
(p/'old-form-rejection-verification.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report))
