from pathlib import Path
import json,subprocess,re,hashlib,os
os.umask(0o077)
p=Path('/opt/hrms-release-backups/parallel-copy-web-ad51e74-20261201-r11');root=p/'source/apps/web'
assert not (p/'web-full-verification.json').exists()
specific=json.loads((p/'web-tests.json').read_text());assert specific['status']=='PASS' and specific['five_artifacts_equal']
completed=dict(specific['completed_files']);all_files=sorted(str(f.relative_to(root)) for f in (root/'src/test').glob('*.test.*'));remaining=[f for f in all_files if f not in completed]
manifest=json.loads((p/'source-manifest.json').read_text())
assert int((p/'web-full-remaining.exit').read_text())==0
for key in ['builder_image','runtime_image']:
 assert subprocess.check_output(['docker','image','inspect',specific[key],'--format','{{.Id}}'],text=True).strip()==specific[key]
s=(p/'web-full-remaining.txt').read_text();assert 'Unhandled Errors' not in s
extra={n:int(c) for n,c in re.findall(r'✓ (src/test/[^\s]+) \((\d+) tests?\)',s)}
assert set(extra)==set(remaining) and not set(extra)&set(completed)
completed.update(extra);assert set(completed)==set(all_files)
for name,h in manifest['files'].items():assert hashlib.sha256((p/'source'/name).read_bytes()).hexdigest()==h,name
report=dict(specific,source_fingerprints_checked_before_and_after=True,scope='FULL_WEB_TEST_SUITE_PARTITIONED_SAME_BUILDER',not_full_regression=False,completed_files=completed,total_files=len(completed),total_tests=sum(completed.values()),remaining_files=len(remaining),remaining_tests=sum(extra.values()),first_failure_stops_remaining_run=True,formal_not_changed=True,remaining_log_sha256=hashlib.sha256((p/'web-full-remaining.txt').read_bytes()).hexdigest())
report.update(verification_only_resume=True,no_tests_rerun=True,original_test_process_exit=0,original_report_was_not_created=True,original_full_script_sha256=hashlib.sha256((p/'web-full.py').read_bytes()).hexdigest())
(p/'web-full-verification.json').write_text(json.dumps(report,indent=2)+'\n');print('Full Web',report['total_files'],report['total_tests'],'PASS')
