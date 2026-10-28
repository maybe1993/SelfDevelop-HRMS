set -euo pipefail
cd /opt/hrms
release_dir=/opt/hrms-release-backups/fdb6039-20261028-r1
builder=hrms-web-test:fdb6039-20261028-r1
web=hrms-web:fdb6039-20261028-r1
python3 - "$release_dir/web-test-build.json" "$builder" <<'PYBUILD'
import json,pathlib,sys
pathlib.Path(sys.argv[1]).write_text(json.dumps({'services':{'web':{'image':sys.argv[2],'build':{'target':'builder'}}}}))
PYBUILD
HRMS_ROOT=/opt/hrms docker compose -f infra/docker-compose.yml -f "$release_dir/web-test-build.json" --env-file .env build web </dev/null
docker run --rm --pull=never --network none --cpus 0.75 --memory 1g --pids-limit 128 "$builder" npm test -- --maxWorkers=1 --minWorkers=1 </dev/null
python3 - "$builder" "$web" "$release_dir" <<'PYWEB'
import subprocess,json,pathlib,sys,datetime
builder,web,root=sys.argv[1:]
run=lambda a:subprocess.check_output(a,text=True)
def hashes(image,folder):
    output=run(['docker','run','--rm','--pull=never','--network','none','--read-only','--entrypoint','sh',image,'-c','cd '+folder+" && find . -type f -exec sha256sum {} + | sort"])
    return {line.split(None,1)[1].strip():line.split()[0] for line in output.splitlines()}
built=hashes(builder,'/build/dist');published=hashes(web,'/usr/share/nginx/html')
assert built and all(published.get(name)==digest for name,digest in built.items()), '测试阶段的前端产物与发布镜像不一致'
image=json.loads(run(['docker','image','inspect',web]))[0]['Id']
pathlib.Path(root,'web-tests.json').write_text(json.dumps(dict(status='PASS',image=image,builder_image=json.loads(run(['docker','image','inspect',builder]))[0]['Id'],static_files_checked=len(built),build_and_unit_tests=True,checked_at_utc=datetime.datetime.now(datetime.timezone.utc).isoformat()),indent=2)+'\n')
print('前端测试及发布文件逐份比对 PASS',len(built))
PYWEB
