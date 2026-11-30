from pathlib import Path
import subprocess,json,hashlib,os
os.umask(0o077)
p=Path('/opt/hrms-release-backups/annual-recovery-wage-web-945a69c-20261201-r4')
image='hrms-web-test:'+p.name
names=subprocess.check_output(['docker','ps','--filter','ancestor='+image,'--format','{{.Names}}'],text=True).splitlines();assert len(names)==1
name=names[0]
def metadata(n):
 d=json.loads(subprocess.check_output(['docker','inspect',n],text=True))[0]
 return dict(id=d['Id'],image=d['Image'],started_at=d['State']['StartedAt'],pid=d['State']['Pid'],command=d['Config']['Cmd'],environment_sha256=hashlib.sha256(json.dumps(sorted(d['Config']['Env'])).encode()).hexdigest(),memory=d['HostConfig']['Memory'],nano_cpus=d['HostConfig']['NanoCpus'])
formal_names=['hrms-api-1','hrms-web-1','hrms-postgres-1','hrms-redis-1','hrms-nginx-1','new-api-for-dev']
formal={n:metadata(n) for n in formal_names};before=metadata(name);assert before['nano_cpus']==1000000000
subprocess.run(['docker','update','--cpus','1.5',name],check=True,stdout=subprocess.DEVNULL)
after=metadata(name);assert after['nano_cpus']==1500000000
assert {k:v for k,v in before.items() if k!='nano_cpus'}=={k:v for k,v in after.items() if k!='nano_cpus'}
assert formal=={n:metadata(n) for n in formal_names}
report=dict(status='PASS',scope='LIVE_FINAL_WEB_TEST_RESOURCE_CHANGE_ONLY',container=name,before=before,after=after,process_not_restarted=True,source_command_environment_unchanged=True,formal_and_other_app_unchanged=True,not_performance_acceptance=True)
(p/'resource-adjustment-r1.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report),flush=True)
