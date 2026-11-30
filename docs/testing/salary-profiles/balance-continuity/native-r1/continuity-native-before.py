from pathlib import Path
import subprocess,json,ast,os
os.umask(0o077)
p=Path('/opt/hrms-release-backups/balance-continuity-api-dd9f3fe-20261130-r1');old=p.parent/'annual-balance-api-4785fcd-20261130-r4';out=p/'native-readback-r1';out.mkdir(mode=0o700)
assert subprocess.check_output(['docker','inspect','mk-select-demo-api','--format','{{.Image}}'],text=True).strip()==json.loads((p/'api-audit.json').read_text())['image']
tree=ast.parse((old/'native-baseline-r2.py').read_text());code=next(ast.literal_eval(n.value)for n in tree.body if isinstance(n,ast.Assign)and any(isinstance(t,ast.Name)and t.id=='code'for t in n.targets))
r=subprocess.run(['docker','exec','-i','mk-select-demo-api','python','-'],input=code,text=True,capture_output=True)
if r.returncode:(out/'error.private.log').write_text(r.stderr);raise RuntimeError('实操前资料基线未完成')
s=json.loads(r.stdout);assert len(s)==109
with(out/'before-fingerprints.private.json').open('x')as f:json.dump(s,f,indent=2)
report=dict(status='PASS',scope='PRE_NATIVE_COMPLETE_CURRENT_DATA_FINGERPRINT_BASELINE_ONLY',tables=109,rows=sum(v['count']for v in s.values()),excluded_login_fields=s['app_user']['excluded_login_fields'],not_native_acceptance=True,formal_not_changed=True)
(out/'before-verification.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report))
