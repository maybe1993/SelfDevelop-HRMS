from pathlib import Path
import json,subprocess,re,hashlib,os
os.umask(0o077)
p=Path('/opt/hrms-release-backups/annual-recovery-wage-web-4069cf3-20261201-r1-selector-check');p.mkdir(mode=0o700)
source=Path('/opt/hrms-release-backups/recovery-explanation-selector-check.test.tsx');source.chmod(0o644)
base=Path('/opt/hrms-release-backups/annual-recovery-wage-web-4069cf3-20261201-r1')
old=(base/'source/apps/web/src/test/annual-recovery-explanation.test.tsx').read_text()
assert source.read_text()==old.replace("{ name: '明细' }", "{ name: /明\\s*细/ }")
image='hrms-web-test:'+base.name;imageid=subprocess.check_output(['docker','image','inspect',image,'--format','{{.Id}}'],text=True).strip()
cmd=['docker','run','--rm','--pull=never','--network','none','--cpus','.5','--memory','3g','--pids-limit','256','-e','DEBUG_PRINT_LIMIT=3000','-v',str(source)+':/build/src/test/annual-recovery-explanation.test.tsx:ro',imageid,'npm','test','--','src/test/annual-recovery-explanation.test.tsx','--maxWorkers=1','--minWorkers=1','--testTimeout=180000','--hookTimeout=180000','--bail=1']
(p/'command.json').write_text(json.dumps(cmd,indent=2)+'\n')
with(p/'diagnostic.txt').open('x')as out:r=subprocess.run(cmd,stdout=out,stderr=subprocess.STDOUT)
(p/'diagnostic.exit').write_text(str(r.returncode)+'\n');print('Diagnostic exit',r.returncode,flush=True)
if r.returncode:raise SystemExit(r.returncode)
s=(p/'diagnostic.txt').read_text();assert 'Unhandled Errors' not in s
assert re.findall(r'✓ (src/test/[^\s]+) \((\d+) tests?\)',s)==[('src/test/annual-recovery-explanation.test.tsx','4')]
m=json.loads((base/'source-manifest.json').read_text())
for name,h in m['files'].items():assert hashlib.sha256((base/'source'/name).read_bytes()).hexdigest()==h,name
report=dict(status='PASS',scope='SAME_UNCHANGED_R1_BUILDER_SELECTOR_DIAGNOSTIC_ONLY',image=imageid,tests=4,only_changed_test_selector=True,frozen_source_unchanged=True,not_final_web_acceptance=True,formal_unchanged=True,demo_unchanged=True)
(p/'verification.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report),flush=True)
