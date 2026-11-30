"""只读核对Safari后隔离库原109类资料及专用员工新增历史。"""
from pathlib import Path
import subprocess,json,os,ast
from collections import Counter
os.umask(0o077)
p=Path('/opt/hrms-release-backups/annual-balance-api-4785fcd-20261130-r4');out=p/'native-first-round-r2';out.mkdir(mode=0o700)
baseline=json.loads((p/'native-preparation-r2/before-row-fingerprints.json').read_text())
tree=ast.parse((p/'native-baseline-r2.py').read_text());code=next(ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='code' for t in n.targets))
r=subprocess.run(['docker','exec','-i','mk-select-demo-api','python','-'],input=code,text=True,capture_output=True)
if r.returncode:(out/'error.private.log').write_text(r.stderr);raise RuntimeError('只读资料核对未完成')
after=json.loads(r.stdout);assert set(after)==set(baseline) and len(after)==109
assert all(after[n]['fields']==baseline[n]['fields'] for n in baseline)
assert all(not(Counter(baseline[n]['row_fingerprints'])-Counter(after[n]['row_fingerprints'])) for n in baseline)
added={n:after[n]['count']-baseline[n]['count'] for n in baseline if after[n]['count']!=baseline[n]['count']}
assert added=={'employee':1,'lifecycle_event':1,'salary_profile':2,'payroll_annual_plan':2},added
(out/'after-row-fingerprints.private.json').write_text(json.dumps(after,indent=2)+'\n')
report=dict(status='PASS',scope='SYNTHETIC_POST_SAFARI_ORIGINAL_ROW_PRESERVATION_ONLY',tables_checked=109,original_rows_checked=sum(x['count'] for x in baseline.values()),original_rows_preserved=True,original_accounts_roles_passwords_preserved=True,excluded_login_fields=baseline['app_user']['excluded_login_fields'],added_rows=added,formal_not_changed=True,no_payroll_calculation_lock_issue_or_receipt=True,not_full_native_acceptance=True)
(out/'verification.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report))
