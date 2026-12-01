"""核对独立站点已切换的运行版本、入口和正式服务运行标识。"""
import hashlib
import json
from pathlib import Path
import subprocess

root=Path('/opt/hrms-release-backups')
tools=root/'demo-proof-0073-tools-20261202-r1'
release=root/'demo-proof-0073-safari-20261202-r1'
state=json.loads((release/'state.private.json').read_text())
previous=json.loads((root/'demo-comp-0072-safari-20261202-r1/state.private.json').read_text())
before=json.loads((tools/'formal-before.json').read_text())
def run(args):
    return subprocess.check_output(args,text=True,timeout=15).strip()
def digest(url):
    data=subprocess.check_output(['curl','-fsS','--max-time','5',url],timeout=8)
    return hashlib.sha256(data).hexdigest()
assert state['phase']=='ACTIVE' and state['source_revision']=='0072_comp_expiry_policy' and state['target_revision']=='0073_leave_proof_original'
entry='http://127.0.0.1:18091'
ready=json.loads(run(['curl','-fsS','--max-time','5',entry+'/readyz']))['checks']
assert ready=={'database':'ok','redis':'ok'}
assert all(digest(entry+'/'+name)==sha for name,sha in state['artifact_files'].items())
pg=state['candidate_ids']['postgres']
revision=run(['docker','exec','-e','PGOPTIONS=-c default_transaction_read_only=on',pg,'sh','-ec','exec psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atqc "SELECT version_num FROM alembic_version"'])
assert revision=='0073_leave_proof_original'
for name in ('api','web','postgres','redis'):
    prior=previous['candidate_ids'][name]
    assert run(['docker','inspect','--format','{{.State.Running}}',prior])=='true'
for spec in previous['proxy_candidates'].values():
    assert run(['docker','inspect','--format','{{.State.Running}}',spec['id']])=='false'
ids=run(['docker','ps','--no-trunc','--filter','publish=8080','--format','{{.ID}}']).split()
items=sorted(run(['docker','inspect','--format','{{.Id}}|{{.Image}}|{{.State.StartedAt}}|{{.State.Running}}',i]) for i in ids)
assert len(ids)==before['published_8080_count'] and hashlib.sha256(chr(10).join(items).encode()).hexdigest()==before['sha256']
result=dict(status='PASS',database_and_cache_ready=True,candidate_database_revision=revision,
        entry_artifacts_compared=len(state['artifact_files']),all_entry_files_match_tested_image=True,
        old_database_api_web_cache_running=True,old_proxy_pair_retained=True,formal_8080_identity_and_start_unchanged=True)
with (release/'active-check.json').open('x') as f:json.dump(result,f,indent=2)
print(json.dumps(result))
