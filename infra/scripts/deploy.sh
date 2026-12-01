#!/usr/bin/env bash
# 服务器上的分步发布入口。源码按既定 tar 方式上传；不拉取仓库、不覆盖本地修改。
set -euo pipefail
DEPLOY_DIR="${DEPLOY_DIR:-/opt/hrms}"
cd "$DEPLOY_DIR"
export HRMS_ROOT="$DEPLOY_DIR"
: "${IMAGE_TAG:?请指定唯一发布 IMAGE_TAG，不能使用 latest}"
[[ "$IMAGE_TAG" =~ ^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,100}$ && "$IMAGE_TAG" != latest ]] || { echo '发布版本名称无效。' >&2; exit 2; }
state="${RELEASE_DIR:-/opt/hrms-release-backups/$IMAGE_TAG}"
manifest="$state/source-manifest.json"
compose=(docker compose -f infra/docker-compose.yml --env-file .env)
mkdir -p "$state"; chmod 700 "$state"
[ -f "$manifest" ] || { echo '缺少已核对的源码清单。' >&2; exit 2; }
export IMAGE_TAG
export SOURCE_REVISION=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["revision"])' "$manifest")
export SOURCE_MANIFEST_SHA256=$(sha256sum "$manifest" | cut -d' ' -f1)
verify_source() {
  python3 - "$manifest" <<'PYSOURCE'
import hashlib,json,pathlib,sys
m=json.load(open(sys.argv[1]))
for name,digest in m["files"].items():
    p=pathlib.Path(name)
    assert p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest()==digest, "上传的文件与清单不一致："+name
print("源码清单核对通过")
PYSOURCE
}
wait_services() {
  local ready attempt service
  for attempt in $(seq 1 60); do
    ready=1
    for service in api web; do
      [ "$(docker inspect "hrms-$service-1" --format '{{.State.Health.Status}}')" = healthy ] || ready=0
    done
    if [ "$ready" = 1 ]; then return 0; fi
    sleep 2
  done
  echo '新服务未在规定时间内就绪。' >&2; return 1
}
reload_proxy() {
  "${compose[@]}" exec -T nginx nginx -t </dev/null
  "${compose[@]}" exec -T nginx nginx -s reload </dev/null
}
wait_entrypoint() {
  local attempt
  # nginx -s reload 仅发送信号；新进程完成解析后入口才真正就绪。
  for attempt in $(seq 1 30); do
    if curl --fail --silent --max-time 3 http://127.0.0.1:8080/healthz >/dev/null && \
       curl --fail --silent --max-time 3 http://127.0.0.1:8080/readyz >/dev/null; then
      echo '入口健康与资料连接检查通过。'; return 0
    fi
    sleep 1
  done
  echo '入口在规定时间内仍不可用。' >&2; return 1
}
revoke_logins_before_rollback() {
  # 旧镜像不认识新的登录版本；先停入口目标并撤销缓存，避免旧登录复活。
  "${compose[@]}" stop api web || return 1
  docker exec hrms-redis-1 sh -ec '
    export REDISCLI_AUTH="$REDIS_PASSWORD"
    [ "$(redis-cli --raw ping)" = PONG ]
    for pattern in "session:*" "csrf:*"; do
      keys=$(redis-cli --raw --scan --pattern "$pattern")
      for key in $keys; do
        result=$(redis-cli --raw del "$key")
        [ "$result" = 1 ] || [ "$result" = 0 ]
      done
    done
    [ "$(redis-cli --raw save)" = OK ]
  ' || return 1
  echo '旧登录已撤销并保存，可以恢复旧镜像。'
}
rollback() {
  [ -f "$state/rollback.json" ] && [ -f "$state/env.before" ] || { echo '缺少回退资料。' >&2; return 1; }
  [ -f infra/scripts/check-payroll-tax-rollback.sql ] || { echo '缺少工资个税回退核对文件，已暂停回退。' >&2; return 1; }
  docker exec -i hrms-postgres-1 sh -ec 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < infra/scripts/check-payroll-tax-rollback.sql || return 1
  # 旧应用可能不识别具体期间锁定，存在有效锁定时保留当前版本等待核对。
  docker exec -i hrms-postgres-1 sh -ec 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' <<'SQLLOCK' || return 1
DO $$
BEGIN
  IF to_regclass('public.attendance_lock_event') IS NOT NULL THEN
    IF EXISTS (
      SELECT 1 FROM (
        SELECT DISTINCT ON (lock_id) action
        FROM attendance_lock_event ORDER BY lock_id, id DESC
      ) latest WHERE action = 'locked'
    ) THEN
      RAISE EXCEPTION '存在有效考勤期间锁定，请先核对版本兼容性；自动回退已暂停';
    END IF;
  END IF;
  IF to_regclass('public.schedule_overlap_event') IS NOT NULL THEN
    IF EXISTS (SELECT 1 FROM (
      SELECT DISTINCT ON (version_id) action FROM schedule_overlap_event ORDER BY version_id,id DESC
    ) latest WHERE action='enabled') THEN
      RAISE EXCEPTION '存在启用的排班检查版本，请先核对兼容性；自动回退已暂停';
    END IF;
  END IF;
  IF to_regclass('public.schedule_edit_event') IS NOT NULL THEN
    IF EXISTS (SELECT 1 FROM (
      SELECT DISTINCT ON (version_id) action FROM schedule_edit_event ORDER BY version_id,id DESC
    ) latest WHERE action='enabled') THEN
      RAISE EXCEPTION '存在启用的排班期限版本，请先核对兼容性；自动回退已暂停';
    END IF;
  END IF;
  IF to_regclass('public.schedule_week_event') IS NOT NULL THEN
    IF EXISTS (SELECT 1 FROM (
      SELECT DISTINCT ON (version_id) action FROM schedule_week_event ORDER BY version_id,id DESC
    ) latest WHERE action='enabled') THEN
      RAISE EXCEPTION '存在启用的每周排班预警，请先核对兼容性；自动回退已暂停';
    END IF;
  END IF;
  IF to_regclass('public.schedule_period_event') IS NOT NULL THEN
    IF EXISTS (SELECT 1 FROM (
      SELECT DISTINCT ON (version_id) action FROM schedule_period_event ORDER BY version_id,id DESC
    ) latest WHERE action='enabled') THEN
      RAISE EXCEPTION '存在启用的周期排班预警，请先核对兼容性；自动回退已暂停';
    END IF;
  END IF;
  IF to_regclass('public.schedule_calendar_event') IS NOT NULL THEN
    IF EXISTS (SELECT 1 FROM (
      SELECT DISTINCT ON (version_id) action FROM schedule_calendar_event ORDER BY version_id,id DESC
    ) latest WHERE action='enabled') THEN
      RAISE EXCEPTION '存在启用的日历排班限制，请先核对兼容性；自动回退已暂停';
    END IF;
  END IF;
  IF to_regclass('public.overtime_cap_event') IS NOT NULL THEN
    IF EXISTS (SELECT 1 FROM (
      SELECT DISTINCT ON (version_id) action FROM overtime_cap_event ORDER BY version_id,id DESC
    ) latest WHERE action='enabled') THEN
      RAISE EXCEPTION '存在启用的周期加班上限，请先核对兼容性；自动回退已暂停';
    END IF;
  END IF;
  IF to_regclass('public.trip_execution_event') IS NOT NULL THEN
    IF EXISTS (SELECT 1 FROM trip_execution_event) OR EXISTS (SELECT 1 FROM daily_attendance WHERE trip_minutes IS NOT NULL OR trip_basis IS NOT NULL) THEN
      RAISE EXCEPTION '存在出差单列分钟启停历史或日报依据，请先核对旧版本兼容性；自动回退已暂停';
    END IF;
  END IF;
  IF to_regclass('public.outing_execution_event') IS NOT NULL THEN
    IF EXISTS (SELECT 1 FROM outing_execution_event) OR EXISTS (SELECT 1 FROM daily_attendance WHERE outing_minutes IS NOT NULL OR outing_basis IS NOT NULL) THEN
      RAISE EXCEPTION '存在外出单列分钟启停历史或日报依据，请先核对旧版本兼容性；自动回退已暂停';
    END IF;
  END IF;
  IF EXISTS (SELECT 1 FROM flow_instance WHERE business_type='business_trip'
    AND (form_snapshot::jsonb ? 'time_mode' OR form_snapshot::jsonb ? 'start_time' OR form_snapshot::jsonb ? 'end_time')) THEN
    RAISE EXCEPTION '存在申报时刻型出差申请（含未批准单），请先核对旧版本兼容性；自动回退已暂停';
  END IF;
  IF to_regclass('public.public_outing_approval_effect') IS NOT NULL THEN
    IF EXISTS (SELECT 1 FROM public_outing_approval_effect) THEN
      RAISE EXCEPTION '存在公出批准凭据，请先核对旧版本兼容性；自动回退已暂停';
    END IF;
  END IF;
END $$;
SQLLOCK
  revoke_logins_before_rollback || return 1
  cp -p "$state/env.before" .env || return 1
  docker compose -f infra/docker-compose.yml -f "$state/rollback.json" --env-file .env up -d --no-deps api web || return 1
  wait_services || return 1
  reload_proxy || return 1
  wait_entrypoint || return 1
  echo '已恢复切换前的镜像和运行配置；未回退数据库。'
}
case "${1:-}" in
  build)
    verify_source
    [ "$(df -P / | awk 'NR==2 {gsub(/%/,"",$5);print $5}')" -lt 80 ] || { echo '磁盘空间不足。' >&2; exit 2; }
    "${compose[@]}" build api web
    python3 infra/scripts/audit-image.py "hrms-api:$IMAGE_TAG" "$manifest" api > "$state/api-audit.json"
    python3 infra/scripts/audit-image.py "hrms-web:$IMAGE_TAG" "$manifest" web > "$state/web-audit.json"
    echo '镜像构建与内容检查通过；尚未切换服务。'
    ;;
  activate)
    verify_source
    api_image=$(docker image inspect "hrms-api:$IMAGE_TAG" --format '{{.Id}}')
    web_image=$(docker image inspect "hrms-web:$IMAGE_TAG" --format '{{.Id}}')
    python3 - "$state" "$api_image" "$web_image" <<'PYGATE'
import json,pathlib,sys
p=pathlib.Path(sys.argv[1])
for name,image in [("api-audit.json",sys.argv[2]),("api-tests.json",sys.argv[2]),("web-audit.json",sys.argv[3]),("web-tests.json",sys.argv[3])]:
    d=json.loads((p/name).read_text());assert d["status"]=="PASS" and d["image"]==image, "验证记录与发布镜像不一致："+name
assert (p/"rollback.json").is_file() and (p/"env.before").is_file(), "缺少回退资料"
PYGATE
    # 新的一次性候选检查还须完整收尾；中断、部分通过和记录被改写均不能切换。
    if [ -f "$state/candidate-run.json" ]; then
      python3 infra/scripts/check-candidate.py verify-release --state "$state" \
        --api-image "$api_image" --web-image "$web_image"
    fi
    on_failure() { local result=$?; trap - ERR; echo '切换失败，开始恢复旧发布。' >&2; rollback || echo '自动恢复失败，请检查服务器。' >&2; exit "$result"; }
    trap on_failure ERR
    python3 - "$IMAGE_TAG" <<'PYTAG'
import os,pathlib,re,sys
p=pathlib.Path(".env");mode=p.stat().st_mode&0o777
s=p.read_text();s=re.sub(r"(?m)^IMAGE_TAG=.*\n?", "", s)
tmp=p.with_name(".env.release-tmp");tmp.write_text(s.rstrip()+"\nIMAGE_TAG="+sys.argv[1]+"\n");tmp.chmod(mode);os.replace(tmp,p)
PYTAG
    "${compose[@]}" up -d --no-deps api web
    wait_services
    "${compose[@]}" exec -T api alembic upgrade head </dev/null
    reload_proxy
    wait_entrypoint
    [ "$(docker inspect hrms-api-1 --format '{{.Image}}')" = "$api_image" ]
    [ "$(docker inspect hrms-web-1 --format '{{.Image}}')" = "$web_image" ]
    trap - ERR
    echo '新镜像已启用；请继续 Safari 双账号检查。'
    ;;
  rollback) rollback ;;
  check)
    exec python3 infra/scripts/check-candidate.py check --source "$DEPLOY_DIR" --state "$state" --tag "$IMAGE_TAG"
    ;;
  *) echo '用法：IMAGE_TAG=<唯一版本> bash infra/scripts/deploy.sh build|check|activate|rollback' >&2; exit 2 ;;
esac
