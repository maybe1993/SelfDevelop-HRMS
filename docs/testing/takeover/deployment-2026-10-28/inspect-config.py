import subprocess,json
from pathlib import Path
def run(args):return subprocess.check_output(args,text=True)
base=json.loads(run(['docker','inspect','hrms-api-1']))[0]['Image']
refs=[base,'hrms-api:latest']
result={}
base_env={}
for ref in refs:
 x=json.loads(run(['docker','image','inspect',ref]))[0]
 env=dict(item.split('=',1) for item in x['Config']['Env'])
 if ref==base:base_env=env
 result[ref]={'id':x['Id'],'environment_names':sorted(env),'extra_names_vs_base':sorted(set(env)-set(base_env)), 'nonempty_sensitive_names':[k for k,v in env.items() if v and any(t in k.upper() for t in ['PASSWORD','SECRET','DATABASE_URL','REDIS_URL','TOKEN','API_KEY'])]}
# 仅读取配置中的镜像名称，不输出展开后的环境或口令。
result['compose_images']=run(['docker','compose','-f','infra/docker-compose.yml','--env-file','.env','config','--images']).splitlines()
print(json.dumps(result,ensure_ascii=False,indent=2))
