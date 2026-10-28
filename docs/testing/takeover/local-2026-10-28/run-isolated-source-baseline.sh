#!/usr/bin/env bash
# 只在原测试服务器执行。临时库只含新建空表；不复制现有业务资料，不使用现有口令。
set -euo pipefail
cd /opt/hrms
api_image=$(docker inspect hrms-api-1 --format '{{.Image}}')
expected_image=sha256:87de7fbae20678829b229e1c88dcb8e40bc8730f580487d0d0987b336bfd8bf7
[ "$api_image" = "$expected_image" ] || { echo '运行版本已变化，请重新核对。' >&2; exit 2; }
pg_image=$(docker inspect hrms-postgres-1 --format '{{.Image}}')
run_key="hrms-takeover-$(date +%s)-$$"
net="$run_key-net"
pg="$run_key-pg"
cleanup() {
  docker rm -f "$pg" >/dev/null 2>&1 || true
  docker network rm "$net" >/dev/null 2>&1 || true
}
trap cleanup EXIT
trap 'exit 130' INT TERM
date -Is
printf '测试镜像：%s\n数据库镜像：%s\n临时环境：%s\n' "$api_image" "$pg_image" "$run_key"
docker network create --internal "$net" >/dev/null
docker run -d --pull=never --name "$pg" --network "$net" --network-alias isolated-db \
  --cpus 0.5 --memory 512m --pids-limit 128 \
  --tmpfs /var/lib/postgresql/data:rw,nosuid,size=256m \
  -e POSTGRES_USER=isolated -e POSTGRES_PASSWORD=isolated-test-only \
  -e POSTGRES_DB=isolated "$pg_image" >/dev/null
ready=0
for attempt in $(seq 1 30); do
  if docker exec "$pg" pg_isready -U isolated -d isolated >/dev/null 2>&1; then ready=1; break; fi
  sleep 1
done
[ "$ready" = 1 ] || { echo '临时数据库未就绪。' >&2; exit 3; }
run_api() {
  docker run --rm --pull=never --network "$net" --read-only \
    --tmpfs /tmp:rw,noexec,nosuid,size=64m --cpus 0.75 --memory 512m --pids-limit 128 \
    --cap-drop ALL --security-opt no-new-privileges \
    -e PYTHONDONTWRITEBYTECODE=1 \
    -e DATABASE_URL=postgresql+asyncpg://isolated:isolated-test-only@isolated-db:5432/isolated \
    -e REDIS_URL=redis://127.0.0.1:1/0 \
    -e SECRET_KEY=isolated-test-only-not-a-real-key-000000 \
    -e CSRF_SECRET=isolated-test-only-not-a-real-key-111111 \
    -v /opt/hrms/apps/api/tests:/app/tests:ro \
    -v /opt/hrms/apps/api/app:/app/app:ro \
    -v /opt/hrms/apps/api/alembic:/app/alembic:ro \
    -v /opt/hrms/apps/api/alembic.ini:/app/alembic.ini:ro \
    --entrypoint "$1" "$api_image" "${@:2}" </dev/null
}
printf '测试使用已核对的服务器源码和运行镜像依赖，未证明旧镜像可直接重建服务。\n'
printf '在新建空库执行迁移\n'
run_api alembic upgrade head
printf '原有测试\n'
run_api pytest /app/tests -q -p no:cacheprovider
printf '测试完成，清理临时数据库和网络。\n'
cleanup
trap - EXIT
docker ps --filter "name=$run_key" --format '{{.Names}}'
docker network ls --filter "name=$run_key" --format '{{.Name}}'
date -Is
