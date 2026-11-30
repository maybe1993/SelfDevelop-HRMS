"""只给已确认存活的最终测试进程增加少量CPU，不重启或改来源。"""
from pathlib import Path
import subprocess,json,hashlib,os
os.umask(0o077)
p=Path('/opt/hrms-release-backups/balance-continuity-api-dd9f3fe-20261130-r1');w=p.parent/'balance-continuity-web-dd9f3fe-20261130-r1';out=p/'resource-change-r1';out.mkdir(mode=0o700)
api=json.loads((p/'api-audit.json').read_text())['image'];builder=json.loads((w/'web-tests.json').read_text())['builder_image']
def inspect(cid):return json.loads(subprocess.check_output(['docker','inspect',cid],text=True))[0]
def describe(d):return dict(id=d['Id'],name=d['Name'],image=d['Image'],pid=d['State']['Pid'],started=d['State']['StartedAt'],running=d['State']['Running'],nano_cpus=d['HostConfig']['NanoCpus'],environment_sha256=hashlib.sha256(json.dumps(d['Config']['Env'],sort_keys=True).encode()).hexdigest(),arguments_sha256=hashlib.sha256(json.dumps(d['Args']).encode()).hexdigest())
targets=[]
for cid in subprocess.check_output(['docker','ps','-q'],text=True).split():
 d=inspect(cid);args=d['Args'];mounted=any(m['Source']==str(p/'source/apps/api/tests') and m['Destination']=='/app/tests'for m in d['Mounts'])
 if(d['Image']==api and mounted and 'pytest'in args)or(d['Image']==builder and 'test'in args):targets.append(describe(d))
assert len(targets)==2 and all(t['running']for t in targets)
formal={n:describe(inspect(n))for n in ['hrms-api-1','hrms-web-1','hrms-postgres-1','hrms-redis-1','hrms-nginx-1','new-api-for-dev']}
after=[]
for before in targets:
 subprocess.run(['docker','update','--cpus','1.25',before['id']],check=True,stdout=subprocess.DEVNULL)
 current=describe(inspect(before['id']));assert current['running'] and current['nano_cpus']==1250000000
 for key in ['id','image','pid','started','environment_sha256','arguments_sha256']:assert current[key]==before[key],key
 after.append(current)
assert formal=={n:describe(inspect(n))for n in formal}
report=dict(status='PASS',scope='LIVE_TEST_WORKER_CPU_ADJUSTMENT_ONLY',before=targets,after=after,no_restart=True,source_and_environment_and_command_unchanged=True,only_cpu_changed=True,formal_and_other_app_unchanged=True,not_performance_acceptance=True,complete_test_result_not_yet_known=True)
(out/'verification.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(dict(status='PASS',scope=report['scope'],workers=2,cpu_each=1.25,no_restart=True,formal_and_other_app_unchanged=True,not_performance_acceptance=True)))
