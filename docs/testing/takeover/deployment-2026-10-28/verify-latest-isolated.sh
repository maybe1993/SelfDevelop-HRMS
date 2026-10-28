#!/usr/bin/env bash
# 只在原测试服务器执行。临时库只含新建空表；不复制现有业务资料，不使用现有口令。
set -euo pipefail
cd /opt/hrms
api_image=$(docker image inspect hrms-api:latest --format '{{.Id}}')
expected_image=sha256:bd3e4cd8b228aab2ff93aa4a9c5a1b64b772327d5ecf44a905c33661e8c956b9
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
  # env -i 防止历史 docker commit 保存的运行配置进入测试进程。
  # 只挂载测试文件；应用与迁移均使用镜像原件。
  docker run --rm --pull=never --network "$net" --read-only \
    --tmpfs /tmp:rw,noexec,nosuid,size=64m --cpus 0.75 --memory 512m --pids-limit 128 \
    --cap-drop ALL --security-opt no-new-privileges \
    -v /opt/hrms/apps/api/tests:/app/tests:ro \
    --entrypoint env "$api_image" -i \
    PATH=/usr/local/bin:/usr/bin:/bin LANG=C.UTF-8 PYTHONDONTWRITEBYTECODE=1 APP_ENV=development \
    DATABASE_URL=postgresql+asyncpg://isolated:isolated-test-only@isolated-db:5432/isolated \
    REDIS_URL=redis://127.0.0.1:1/0 \
    SECRET_KEY=isolated-test-only-not-a-real-key-000000 \
    CSRF_SECRET=isolated-test-only-not-a-real-key-111111 \
    "$1" "${@:2}" </dev/null
}
printf '在新建空库执行迁移\n'
run_api alembic upgrade head
printf '原有测试\n'
run_api pytest /app/tests -q -p no:cacheprovider
printf '薪资折算检查\n'
run_api python -c 'from decimal import Decimal as D; from app.services.payroll_basis import STANDARD_WORKDAYS, MONTHLY_SALARY_DAYS, OVERTIME_MULTIPLIERS, daily_rate, hourly_rate, daily_rate_for_annual; assert STANDARD_WORKDAYS == MONTHLY_SALARY_DAYS == D("21.75"); assert [str(OVERTIME_MULTIPLIERS[k]) for k in ("workday","restday","holiday")] == ["1.5","2","3"]; assert daily_rate(D("21750")) == D("1000.00"); assert hourly_rate(D("21750")) == D("125.00"); assert daily_rate_for_annual(D("240000"),D("0.5")) != daily_rate_for_annual(D("360000"),D("0.5")); print("薪资折算检查 PASS")'
printf '测试完成，清理临时数据库和网络。\n'
cleanup
trap - EXIT
docker ps --filter "name=$run_key" --format '{{.Names}}'
docker network ls --filter "name=$run_key" --format '{{.Name}}'
date -Is
