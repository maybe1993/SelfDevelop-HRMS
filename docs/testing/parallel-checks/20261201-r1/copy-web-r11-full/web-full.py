from pathlib import Path
import json,subprocess,re,hashlib,os
os.umask(0o077)
p=Path('/opt/hrms-release-backups/parallel-copy-web-ad51e74-20261201-r11');root=p/'source/apps/web'
specific=json.loads((p/'web-tests.json').read_text());assert specific['status']=='PASS'
all_files=sorted(str(f.relative_to(root)) for f in (root/'src/test').glob('*.test.*'))
completed=specific['completed_files'];remaining=[f for f in all_files if f not in completed]
assert set(completed)=={'src/test/annual-balance-review.test.tsx', 'src/test/payroll-payslip-issue.test.tsx', 'src/test/annual-recovery-review.test.tsx', 'src/test/role-system.test.tsx', 'src/test/payroll-display.test.tsx', 'src/test/annual-payment-plans.test.tsx', 'src/test/salary-profiles-page.test.tsx', 'src/test/payroll-period.test.tsx', 'src/test/annual-salary-review.test.tsx', 'src/test/annual-recovery-explanation.test.tsx'}
builder='hrms-web-test:'+p.name
assert subprocess.check_output(['docker','image','inspect',builder,'--format','{{.Id}}'],text=True).strip()==specific['builder_image']
cmd=['docker','run','--rm','--pull=never','--network','none','--cpus','1.5','--memory','3g','--pids-limit','256','-e','DEBUG_PRINT_LIMIT=3000',builder,'npm','test','--',*remaining,'--maxWorkers=1','--minWorkers=1','--testTimeout=180000','--hookTimeout=180000','--bail=1']
(p/'web-full-remaining-command.json').write_text(json.dumps(cmd,indent=2)+'\n')
manifest=json.loads((p/'source-manifest.json').read_text())
for name,h in manifest['files'].items():assert hashlib.sha256((p/'source'/name).read_bytes()).hexdigest()==h,name
with (p/'web-full-remaining.txt').open('x') as out:r=subprocess.run(cmd,stdout=out,stderr=subprocess.STDOUT)
(p/'web-full-remaining.exit').write_text(str(r.returncode)+'\n');print('Remaining Web exit',r.returncode,flush=True)
if r.returncode:raise SystemExit(r.returncode)
s=(p/'web-full-remaining.txt').read_text();assert 'Unhandled Errors' not in s
extra={n:int(c) for n,c in re.findall(r'✓ (src/test/[^\s]+) \((\d+) tests?\)',s)}
assert set(extra)==set(remaining) and not set(extra)&set(completed)
completed.update(extra);assert set(completed)==set(all_files)
for name,h in manifest['files'].items():assert hashlib.sha256((p/'source'/name).read_bytes()).hexdigest()==h,name
report=dict(specific,source_fingerprints_checked_before_and_after=True,scope='FULL_WEB_TEST_SUITE_PARTITIONED_SAME_BUILDER',not_full_regression=False,completed_files=completed,total_files=len(completed),total_tests=sum(completed.values()),remaining_files=len(remaining),remaining_tests=sum(extra.values()),first_failure_stops_remaining_run=True,formal_not_changed=True,remaining_log_sha256=hashlib.sha256((p/'web-full-remaining.txt').read_bytes()).hexdigest())
(p/'web-full-verification.json').write_text(json.dumps(report,indent=2)+'\n');print('Full Web',report['total_files'],report['total_tests'],'PASS')
