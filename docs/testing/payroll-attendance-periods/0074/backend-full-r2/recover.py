"""仅在原候选的独立服务器上分批运行同版后台检查。"""
import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

BASE = Path('/opt/hrms-release-backups/demo-period-flex-ef660b16-20261202-r2-api')
OUT = BASE.parent / 'demo-period-flex-ef660b16-20261202-r2-api-full-recovery-1'
SRC = BASE / 'source'
REV = 'ef660b16ffb6c33bed93a2b23d4fc1c50c3b594a'
IMAGE = 'sha256:36d464fe196c0d91b2e883bce730a22567699acbb8925b930c46cd5833a9e65a'
MODES = ('development', 'production')
def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()
def write(name, **data):
    data['recorded_at_utc'] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    with (OUT / name).open('x') as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
def verify():
    manifest = json.loads((BASE / 'source-manifest.json').read_text())
    assert manifest['revision'] == REV
    for name, digest in manifest['files'].items():
        path = (SRC / name).resolve()
        assert path.is_relative_to(SRC) and sha(path) == digest, name
    assert subprocess.check_output(['docker','image','inspect',IMAGE,'--format','{{.Id}}'], text=True).strip() == IMAGE
    return len(manifest['files'])
def run_step(name, args, mode):
    log = OUT / (name + '.log')
    with log.open('x') as stream:
        result = subprocess.run(['bash', str(OUT/'one-step.sh'), mode, *args], stdout=stream, stderr=subprocess.STDOUT)
    return result.returncode, log
def check_body():
    source_count = verify()
    original = json.loads((BASE/'full-result.json').read_text())
    assert original['exit'] == 137 and original['log_sha256'] == sha(BASE/'full.log')
    raw=(BASE/'full.log').read_text().split('运行模式：development')[-1]
    progress=''.join(re.findall(r'^([.EFsxX]+)(?:\s|$)', raw, re.M))
    failed_indexes=[i for i,c in enumerate(progress) if c in 'EF']
    write('started.json',revision=REV,image=IMAGE,source_files=source_count,original_exit=137,
          original_progress_chars=len(progress),original_nonpassing_markers=len(failed_indexes),original_log_sha256=original['log_sha256'])
    original_script=(SRC/'infra/scripts/run-tests.sh').read_text()
    # 复用项目原有的独立容器、空库升级、健康和薪资检查，仅替换整套 pytest 的调用。
    start=original_script.index('mode=development\n')
    step=original_script[:original_script.index('printf \'检查镜像')] + original_script[original_script.index('run_api() {'):start]
    step=step.replace('trap on_exit EXIT','').replace("trap 'exit 130' INT TERM",'')
    (OUT/'one-step.sh').write_text(step + 'mode="$1"\nshift\nrun_api "$@"\n')
    outer=original_script.replace('  run_api pytest /app/tests -q -p no:cacheprovider','  python3 "$BATCH_SCRIPT" "$mode"')
    assert 'python3 "$BATCH_SCRIPT"' in outer
    (OUT/'suite.sh').write_text(outer)
    env=dict(os.environ,DEPLOY_DIR=str(SRC),API_IMAGE=IMAGE,TEST_RUN_KEY='hrms-check-period-flex-ef660b16-full-r2',
             API_TEST_MEMORY='896m',API_TEST_CPUS='1.25',TEST_REPORT=str(OUT/'probes.json'),BATCH_SCRIPT=str(OUT/'recover.py'))
    with (OUT/'suite.log').open('x') as log:
        result=subprocess.run(['bash', str(OUT/'suite.sh')],env=env,stdout=log,stderr=subprocess.STDOUT)
    checked = verify()
    summaries = [json.loads(p.read_text()) for m in MODES if (p:=OUT/(m+'-summary.json')).is_file()]
    passed=result.returncode==0 and len(summaries)==2 and all(x['status']=='PASS' for x in summaries)
    write('result.json',status='PASS' if passed else 'NEEDS_REVIEW',exit=result.returncode,revision=REV,image=IMAGE,
          sources_rechecked=checked,modes=summaries,probes_completed=(OUT/'probes.json').is_file())
    return int(not passed)
def batch(mode):
    rc,log=run_step(mode+'-collection',['pytest','/app/tests','--collect-only','-q','-p','no:cacheprovider'],mode)
    assert rc==0, 'collection failed'
    # pytest 会按容器工作目录省略 /app 前缀，保留参数化用例的完整名称。
    nodes = [line.removeprefix('/app/') for line in log.read_text().splitlines() if re.match(r'^(?:/app/)?tests/[^:]+\.py::',line)]
    total=re.findall(r'(\d+) tests? collected',log.read_text())[-1]
    assert len(nodes)==int(total) and len(set(nodes))==len(nodes)
    files=list(dict.fromkeys(node.split('::')[0] for node in nodes))
    original=(BASE/'full.log').read_text().split('运行模式：development')[-1]
    progress=''.join(re.findall(r'^([.EFsxX]+)(?:\s|$)', original, re.M))
    priority=list(dict.fromkeys(nodes[i].split('::')[0] for i,c in enumerate(progress) if c in 'EF'))
    files=priority+[p for p in files if p not in priority]
    write(mode+'-plan.json',mode=mode,collected=len(nodes),files=len(files),priority_files=priority,node_list_sha256=hashlib.sha256('\n'.join(nodes).encode()).hexdigest())
    # 每组累计不超过约 180 项。文件整体执行，保留模块内部的顺序。
    groups=[]
    group=[]
    count=0
    for p in files:
        size=sum(n.split('::')[0]==p for n in nodes)
        if group and count+size>180:
            groups.append(group); group=[]; count=0
        group.append(p); count+=size
    if group: groups.append(group)
    results=[]
    flat=[]
    for i,items in enumerate(groups):
        name=f'{mode}-{i+1:02d}'
        expected=sum(n.split('::')[0] in items for n in nodes)
        rc,log=run_step(name,['pytest',*['/app/'+p for p in items],'-q','--tb=line','-p','no:cacheprovider'],mode)
        data=log.read_text(errors='replace')
        counts=[int(x) for x in re.findall(r'(\d+) passed',data)]
        failures=re.findall(r'^(?:FAILED|ERROR) (tests/\S+)',data,re.M)
        passed=len(counts)==1 and counts[0]==expected and rc==0
        detail=dict(index=i+1,files=items,expected=expected,passed=counts[-1] if counts else 0,exit=rc,
                    status='PASS' if passed else 'NEEDS_REVIEW',failed_cases=failures,log_sha256=sha(log))
        write(name+'.json',**detail)
        results.append(detail);flat.extend(items)
    assert flat==files
    passed=all(x['status']=='PASS' for x in results)
    write(mode+'-summary.json',mode=mode,status='PASS' if passed else 'NEEDS_REVIEW',expected=len(nodes),files=len(files),
          batches=len(groups),passed=sum(x['passed'] for x in results),failed_groups=[x['index'] for x in results if x['status']!='PASS'])
    # 即使某组有业务失败，也完成另一种设置和所有健康检查；总结果会从组报告重新核对。
if __name__=='__main__':
    import sys
    if len(sys.argv)==2 and sys.argv[1] in MODES:
        batch(sys.argv[1])
    else:
        assert len(sys.argv)==1 and OUT.is_dir()
        fd=os.open('/tmp/hrms-candidate-check.lock',os.O_RDWR|os.O_NOFOLLOW)
        with os.fdopen(fd,'a') as lock:
            assert os.fstat(lock.fileno()).st_uid==os.getuid()
            fcntl.flock(lock,fcntl.LOCK_EX)
            raise SystemExit(check_body())
