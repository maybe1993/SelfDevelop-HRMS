"""仅清理被本次核对编号标记的R2临时资源，不触碰其他容器。"""
import json
from pathlib import Path
import re
import subprocess as sp

root=Path('/opt/hrms-release-backups')
path=root/'fresh-demo-0065-to-0072-20261202-r2'
data=json.loads((path/'verification.json').read_text())
key=data['check_id']
assert data['status']=='NEEDS-FIX' and data['temporary_resources_cleaned'] is False
assert re.fullmatch(r'mk-select-demo-0072-check-[a-f0-9]{10}', key)
f='label=io.hrms.upgrade-0072-check='+key
def run(cmd):
    return sp.check_output(cmd,text=True,timeout=30).strip()
ids=run(['docker','ps','-aq','--filter',f]).split()
for cid in ids:
    info=json.loads(run(['docker','inspect',cid]))[0]
    assert info['Config']['Labels'].get('io.hrms.upgrade-0072-check')==key
    assert info['Name'].lstrip('/')==key+'-pg' or info['Name'].lstrip('/').startswith(key+'-reader-')
    run(['docker','rm','-f',info['Id']])
nets=run(['docker','network','ls','-q','--filter',f]).split()
for nid in nets:
    info=json.loads(run(['docker','network','inspect',nid]))[0]
    assert info['Labels'].get('io.hrms.upgrade-0072-check')==key and info['Name']==key+'-net' and not info['Containers']
    run(['docker','network','rm',info['Id']])
assert not run(['docker','ps','-aq','--filter',f]) and not run(['docker','network','ls','-q','--filter',f])
state=json.loads((root/'demo-contract-0065-safari-r1/state.private.json').read_text())
pg=state['candidate_ids']['postgres']
info=json.loads(run(['docker','inspect',pg]))[0]
assert info['Config']['Labels'].get('io.hrms.demo-switch')==state['key'] and info['State']['Running']
sql="SELECT count(*) FROM pg_stat_activity WHERE application_name IN ('"+key+"','"+key+"-dump')"
ct=run(['docker','exec','-e','PGOPTIONS=-c default_transaction_read_only=on -c statement_timeout=5000',pg,'sh','-ec','exec psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atqc "$1"','sh',sql])
assert ct=='0'
public=dict(released_owned_temporary_containers=len(ids),released_owned_networks=len(nets),
            source_tagged_read_connections=0,owned_resources_absent=True,
            temporary_private_env_files_absent=not any((path/n).exists() for n in ('copy.private.env','postgres.private.env')))
assert public['temporary_private_env_files_absent']
with (path/'cleanup-r2.json').open('x') as out:
    json.dump(public,out)
print(json.dumps(public))
