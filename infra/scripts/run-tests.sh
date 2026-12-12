#!/usr/bin/env bash
# 仅在服务器运行。测试应用与迁移来自同一镜像，数据库与 Redis 都是独立临时资料。
set -euo pipefail
DEPLOY_DIR="${DEPLOY_DIR:-/opt/hrms}"
cd "$DEPLOY_DIR"
: "${API_IMAGE:?请指定待验证的 API_IMAGE；不再默认使用 latest}"
# 可在带公开报告的发布检查中，同时核对既有报告是否完整。
if [[ -n "${CHECK_ARCHIVE_DIR:-}" || -n "${CHECK_ARCHIVE_SHA256:-}" ]]; then
  : "${CHECK_ARCHIVE_DIR:?请指定要核对的报告目录}"
  : "${CHECK_ARCHIVE_SHA256:?请从已确认的代码版本指定清单核对码}"
  python3 "$DEPLOY_DIR/infra/scripts/verify-check-archive.py" "$CHECK_ARCHIVE_DIR" --expected-sha256 "$CHECK_ARCHIVE_SHA256"
fi
api_image=$(docker image inspect "$API_IMAGE" --format '{{.Id}}')
pg_image="${POSTGRES_IMAGE:-$(docker inspect hrms-postgres-1 --format '{{.Image}}')}"
redis_image="${REDIS_IMAGE:-$(docker inspect hrms-redis-1 --format '{{.Image}}')}"
run_key="${TEST_RUN_KEY:-hrms-check-$(date +%s)-$$}"
[[ "$run_key" =~ ^hrms-check-[a-zA-Z0-9_.-]{1,100}$ ]] || { echo '临时检查名称无效。' >&2; exit 2; }
net="$run_key-net"; pg="$run_key-pg"; cache="$run_key-redis"
report="${TEST_REPORT:-/tmp/$run_key.json}"
cleanup() {
  local bad=0 name
  for name in "$run_key-api" "$pg" "$cache"; do
    if docker container inspect "$name" >/dev/null 2>&1; then
      if [ "$(docker container inspect "$name" --format '{{index .Config.Labels "io.hrms.check-run"}}')" = "$run_key" ]; then
        docker rm -f "$name" >/dev/null || bad=1
      else
        echo '发现同名但不属于本次检查的容器，未删除。' >&2; bad=1
      fi
    fi
  done
  if docker network inspect "$net" >/dev/null 2>&1; then
    if [ "$(docker network inspect "$net" --format '{{index .Labels "io.hrms.check-run"}}')" = "$run_key" ]; then
      docker network rm "$net" >/dev/null || bad=1
    else
      echo '发现同名但不属于本次检查的网络，未删除。' >&2; bad=1
    fi
  fi
  return "$bad"
}
on_exit() {
  local result=$?
  trap - EXIT
  if ! cleanup; then echo '临时测试资料清理失败，请检查。' >&2; result=1; fi
  exit "$result"
}
trap on_exit EXIT
trap 'exit 130' INT TERM
printf '检查镜像：%s\n' "$api_image"
docker network create --internal --label "io.hrms.check-run=$run_key" "$net" >/dev/null
# 审批按人员范围读取申请时查询较长，隔离库须能记录末尾的行锁类型供并发检查核对。
docker run -d --pull=never --name "$pg" --label "io.hrms.check-run=$run_key" --network "$net" --network-alias isolated-db \
  --cpus 0.5 --memory 512m --pids-limit 128 \
  --tmpfs /var/lib/postgresql/data:rw,nosuid,size=256m \
  -e POSTGRES_USER=isolated -e POSTGRES_PASSWORD=isolated-test-only -e POSTGRES_DB=isolated \
  "$pg_image" -c track_activity_query_size=16384 >/dev/null
docker run -d --pull=never --name "$cache" --label "io.hrms.check-run=$run_key" --network "$net" --network-alias isolated-redis \
  --cpus 0.25 --memory 128m --pids-limit 64 "$redis_image" \
  redis-server --requirepass isolated-test-only --save '' --appendonly no >/dev/null
ready=0
for attempt in $(seq 1 30); do
  if docker exec "$pg" pg_isready -U isolated -d isolated >/dev/null 2>&1 && \
     docker exec "$cache" redis-cli -a isolated-test-only ping 2>/dev/null | grep -q PONG; then ready=1; break; fi
  sleep 1
done
[ "$ready" = 1 ] || { echo '临时测试环境未就绪。' >&2; exit 3; }
run_api() {
  # 只在隔离测试中按需汇总，不记录工号、请求内容、账号或具体业务编号。
  if [[ "$1" == pytest && "${HRMS_ROLE_SUMMARY:-0}" == 1 ]]; then
    set -- python -m "$@" -p tests.normal_request_evidence --hrms-role-summary
  fi
  docker run --rm --pull=never --name "$run_key-api" --label "io.hrms.check-run=$run_key" --network "$net" --read-only \
    --tmpfs /tmp:rw,noexec,nosuid,size=64m --cpus "${API_TEST_CPUS:-0.75}" --memory "${API_TEST_MEMORY:-512m}" --pids-limit 128 \
    --cap-drop ALL --security-opt no-new-privileges \
    -v "$DEPLOY_DIR/apps/api/tests:/app/tests:ro" \
    --entrypoint env "$api_image" -i \
    PATH=/usr/local/bin:/usr/bin:/bin LANG=C.UTF-8 PYTHONDONTWRITEBYTECODE=1 APP_ENV="$mode" \
    DATABASE_URL=postgresql+asyncpg://isolated:isolated-test-only@isolated-db:5432/isolated \
    REDIS_URL=redis://:isolated-test-only@isolated-redis:6379/0 \
    SECRET_KEY=isolated-test-only-not-a-real-key-000000 \
    CSRF_SECRET=isolated-test-only-not-a-real-key-111111 \
    "$@" </dev/null
}
mode=development
printf '独立空库迁移\n'
run_api alembic upgrade head
for mode in development production; do
  printf '运行模式：%s\n' "$mode"
  run_api pytest /app/tests -q -p no:cacheprovider
  run_api python -c '
import asyncio
from httpx import ASGITransport, AsyncClient
from app.main import app
async def main():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://isolated") as client:
        for path in ("/healthz", "/readyz"):
            response = await client.get(path)
            assert response.status_code == 200, (path, response.status_code)
            if path == "/readyz":
                assert response.json()["checks"] == {"database": "ok", "redis": "ok"}
    print("完整应用健康与数据库、Redis 连接检查 PASS")
asyncio.run(main())'
done
printf '薪资折算基准检查\n'
run_api python -c '
from decimal import Decimal as D
from app.services.payroll_basis import STANDARD_WORKDAYS, MONTHLY_SALARY_DAYS, OVERTIME_MULTIPLIERS, daily_rate, hourly_rate, daily_rate_for_annual
assert STANDARD_WORKDAYS == MONTHLY_SALARY_DAYS == D("21.75")
assert [str(OVERTIME_MULTIPLIERS[k]) for k in ("workday", "restday", "holiday")] == ["1.5", "2", "3"]
assert daily_rate(D("21750")) == D("1000.00")
assert hourly_rate(D("21750")) == D("125.00")
assert daily_rate_for_annual(D("240000"), D("0.5")) != daily_rate_for_annual(D("360000"), D("0.5"))
print("薪资折算检查 PASS")'
cleanup
trap - EXIT
python3 - "$report" "$api_image" <<'PYREPORT'
import json,sys,datetime,pathlib
p=pathlib.Path(sys.argv[1]);p.parent.mkdir(parents=True,exist_ok=True)
p.write_text(json.dumps(dict(status="PASS",image=sys.argv[2],modes=["development","production"],migration="head",application_probes=True,payroll_basis=True,temporary_resources_cleaned=True,checked_at_utc=datetime.datetime.now(datetime.timezone.utc).isoformat()),ensure_ascii=False,indent=2)+"\n")
PYREPORT
printf '检查通过。记录：%s\n' "$report"
