import subprocess,json,pathlib
code='''import redis,json
from app.core.config import get_settings
r=redis.Redis.from_url(get_settings().REDIS_URL)
counts={}
for prefix in ('session:*','csrf:*'):
    keys=list(r.scan_iter(match=prefix,count=200))
    counts[prefix]=r.unlink(*keys) if keys else 0
remaining=sum(1 for prefix in ('session:*','csrf:*') for _ in r.scan_iter(match=prefix,count=200))
assert remaining==0
print(json.dumps(dict(revoked_counts=counts,old_login_keys_remaining=remaining)))
'''
r=subprocess.run(['docker','exec','-i','hrms-api-1','python','-'],input=code,text=True,capture_output=True)
if r.returncode:raise RuntimeError('旧登录撤销检查未通过；没有输出密钥或登录标识')
checks=json.loads(r.stdout)
p=pathlib.Path('/opt/hrms-release-backups/fdb6039-20261028-r1/rotation-status.json')
d=json.loads(p.read_text());assert d['status']=='PASS';d['session_revocation']=checks;p.write_text(json.dumps(d,indent=2)+'\n')
print(json.dumps(dict(status='PASS',**checks),ensure_ascii=False))
