from pathlib import Path
import subprocess,json,re,datetime
p=Path('/opt/hrms-release-backups/annual-plans-web-3cc60a9-20261130-r1');root=p/'source/apps/web';builder='hrms-web-test:'+p.name;web='hrms-web:'+p.name
files=sorted(str(f.relative_to(root)) for f in (root/'src/test').glob('*.test.*'))
specific=['src/test/annual-payment-plans.test.tsx','src/test/salary-profiles-page.test.tsx','src/test/role-system.test.tsx','src/test/date-picker-language.test.tsx','src/test/components.test.tsx','src/test/approval-display.test.tsx','src/test/portal-request-pages.test.tsx'];completed={}
for phase,chosen in [('specific',specific)]:
 cmd=['docker','run','--rm','--pull=never','--network','none','--cpus','0.5','--memory','3g','--pids-limit','256','-e','DEBUG_PRINT_LIMIT=3000',builder,'npm','test','--',*chosen,'--maxWorkers=1','--minWorkers=1','--testTimeout=180000','--hookTimeout=180000']
 (p/f'web-{phase}-command.json').write_text(json.dumps(cmd,indent=2)+'\n')
 with (p/f'web-{phase}.txt').open('x') as out:r=subprocess.run(cmd,stdout=out,stderr=subprocess.STDOUT)
 (p/f'web-{phase}.exit').write_text(str(r.returncode)+'\n');assert r.returncode==0,phase
 raw=(p/f'web-{phase}.txt').read_text();assert 'Unhandled Errors' not in raw
 got={n:int(c) for n,c in re.findall(r'✓ (src/test/[^\s]+) \((\d+) tests?\)',raw)};assert set(got)==set(chosen) and not set(got)&set(completed);completed.update(got)
 if phase=='specific':print('Specific',len(got),sum(got.values()),'PASS',flush=True)
assert set(completed)==set(specific)
def hashes(img,folder):
 raw=subprocess.check_output(['docker','run','--rm','--pull=never','--network','none','--read-only','--entrypoint','sh',img,'-c','cd '+folder+' && find . -type f -exec sha256sum {} + | sort'],text=True)
 return {l.split(None,1)[1].strip():l.split()[0] for l in raw.splitlines()}
a=hashes(builder,'/build/dist');b=hashes(web,'/usr/share/nginx/html');assert len(a)==5 and all(b.get(n)==v for n,v in a.items())
r=dict(status='PASS',image=subprocess.check_output(['docker','image','inspect',web,'--format','{{.Id}}'],text=True).strip(),builder_image=subprocess.check_output(['docker','image','inspect',builder,'--format','{{.Id}}'],text=True).strip(),scope='ANNUAL_PLAN_WEB_VISIBILITY_STALE_FORMS_AND_SALARY_TARGETED_ONLY',not_full_regression=True,specific_files=len(specific),specific_tests=sum(completed[f] for f in specific),completed_files=completed,static_files_checked=len(a),static_fingerprints=a,runtime_from_tested_builder=True,checked_at_utc=datetime.datetime.now(datetime.timezone.utc).isoformat())
(p/'web-tests.json').write_text(json.dumps(r,indent=2)+'\n');print('Targeted frontend',len(specific),sum(completed.values()),'PASS',flush=True)
