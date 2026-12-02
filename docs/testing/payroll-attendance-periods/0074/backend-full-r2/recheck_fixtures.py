"""在同一服务器程序上，只替换明确列出的测试资料，并分别核对两种设置。"""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
BASE = Path('/opt/hrms-release-backups/demo-period-flex-ef660b16-20261202-r2-api')
def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()
def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--mismatch-count',type=int,required=True)
    parser.add_argument('--suffix',required=True,choices=('four','nine'))
    args=parser.parse_args()
    out=Path.cwd()
    assert out.parent.name.startswith('demo-period-flex-ef660b16-20261202-r2-api-full-recovery-')
    base_manifest=json.loads((BASE/'source-manifest.json').read_text())
    expected=json.loads((out/'fixtures.json').read_text())
    image=json.loads((BASE/'full-started.json').read_text())['image']
    def verify():
        for name,fingerprint in base_manifest['files'].items():
            p=(BASE/'source'/name).resolve()
            assert p.is_relative_to(BASE/'source') and sha(p)==fingerprint
        for k,v in expected.items():
            assert re.fullmatch(r'apps/api/tests/test_[a-z0-9_]+.py',k) and sha(out/k)==v
        assert subprocess.check_output(['docker','image','inspect',image,'--format','{{.Id}}'],text=True).strip()==image
    verify()
    original=json.loads((out.parent/'original-position-diagnostic.json').read_text())
    nodes=[x['node'] for x in original['suspected_failures']]
    if args.suffix=='four':
        nodes=[x for x in nodes if not x.startswith(('tests/test_approval_field_visibility.py','tests/test_outing_execution.py'))]
    else:
        approval='tests/test_approval_field_visibility.py::'
        nodes=[n for n in nodes if not n.startswith(approval)]
        nodes.extend(n for n in (out.parent/'diagnostic-collection.log').read_text().splitlines() if n.startswith(approval))
    assert len(nodes)==args.mismatch_count
    assert all(re.fullmatch(r'tests/test_[a-z0-9_]+\.py::[a-z0-9_]+(?:\[[a-z0-9_]+\])?',n) for n in nodes)
    base_script=(BASE/'source/infra/scripts/run-tests.sh').read_text()
    mount='    -v "$DEPLOY_DIR/apps/api/tests:/app/tests:ro" '+chr(92)
    needle='  run_api pytest /app/tests -q -p no:cacheprovider'
    assert base_script.count(mount)==1 and base_script.count(needle)==1
    mounts='\n'.join('    -v '+shlex.quote(str(out/path)+':/app/tests/'+Path(path).name+':ro')+' '+chr(92) for path in expected)
    # 独立运行两种设置。某一组有业务失败时仍检查另一组，不把执行退出当作业务通过。
    replacement='  set +e\n  run_api pytest '+' '.join(shlex.quote('/app/'+n) for n in nodes)+' -q --tb=line -p no:cacheprovider\n  group_exit=$?\n  set -e\n  echo "$group_exit" > "$RESULT_DIR/$mode.exit"'
    shell=base_script.replace(mount,mount+'\n'+mounts).replace(needle,replacement)
    with (out/'rerun.sh').open('x') as f:f.write(shell)
    env=dict(os.environ,DEPLOY_DIR=str(BASE/'source'),API_IMAGE=image,TEST_RUN_KEY='hrms-check-ef660b16-fix-'+out.name,
             TEST_REPORT=str(out/'probes.json'),RESULT_DIR=str(out),API_TEST_CPUS='0.75',API_TEST_MEMORY='768m')
    with (out/'run.log').open('x') as log:
        result=subprocess.run(['bash',str(out/'rerun.sh')],env=env,stdout=log,stderr=subprocess.STDOUT)
    verify()
    raw=(out/'run.log').read_text(errors='replace')
    summaries={}
    for mode in ['development','production']:
        segment=raw.split('运行模式：'+mode+'\n',1)[-1].split('运行模式：',1)[0]
        mfile=out/(mode+'.exit')
        rc=int(mfile.read_text().strip()) if mfile.is_file() else None
        passed=re.findall(r'(\d+) passed',segment)
        summaries[mode]=dict(exit=rc,passed=int(passed[-1]) if passed else 0,
            failed_cases=[l.split(' - ',1)[0] for l in segment.splitlines() if l.startswith(('FAILED ','ERROR '))])
    ok=result.returncode==0 and all(m['exit']==0 and m['passed']==len(nodes) for m in summaries.values())
    info=dict(status='PASS' if ok else 'NEEDS_REVIEW',revision=base_manifest['revision'],image=image,
              checked_at_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),scoped_cases=nodes,modes=summaries,
              base_source_files_checked_before_after=len(base_manifest['files']),test_overrides=expected,
              log_sha256=sha(out/'run.log'),probes_completed=(out/'probes.json').is_file())
    with (out/'result.json').open('x') as f:json.dump(info,f,ensure_ascii=False,indent=2)
    return int(not ok)
if __name__=='__main__':
    raise SystemExit(main())
