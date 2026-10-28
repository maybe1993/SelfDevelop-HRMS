#!/usr/bin/env bash
# 仅服务器运行；真正删除独立Redis测试键，Compose停止动作使用桩，不影响正式服务。
set -euo pipefail
cd /opt/hrms
name=hs02-rollback-cache-$$
cleanup() { docker rm -fv "$name" >/dev/null 2>&1 || true; }
trap cleanup EXIT
image=$(docker inspect hrms-redis-1 --format '{{.Image}}')
docker run -d --name "$name" --network none --memory 128m --cpus .25 -e REDIS_PASSWORD=isolated-rollback-only "$image" redis-server --requirepass isolated-rollback-only >/dev/null
for i in $(seq 1 30);do docker exec "$name" sh -ec 'REDISCLI_AUTH="$REDIS_PASSWORD" redis-cli ping' 2>/dev/null | grep -q PONG && break;sleep 1;done
docker exec "$name" sh -ec 'export REDISCLI_AUTH="$REDIS_PASSWORD"; redis-cli set session:isolated value; redis-cli set csrf:isolated value; redis-cli set keep:isolated value' >/dev/null
fn=$(python3 - "$name" <<'PY'
import pathlib,sys
s=pathlib.Path('infra/scripts/deploy.sh').read_text();a=s.index('revoke_logins_before_rollback() {');b=s.index('\nrollback() {',a)
print(s[a:b].replace('docker exec hrms-redis-1','docker exec '+sys.argv[1]))
PY
)
# 已读取的仓库函数，替换的仅为本次容器名。
eval "$fn"
mock_compose() { [ "$*" = 'stop api web' ]; }
compose=(mock_compose)
revoke_logins_before_rollback
docker exec "$name" sh -ec 'export REDISCLI_AUTH="$REDIS_PASSWORD"; [ "$(redis-cli exists session:isolated csrf:isolated)" = 0 ]; [ "$(redis-cli get keep:isolated)" = value ]'
echo '独立Redis：会话和CSRF已删除，其他键保留，SAVE成功 PASS'
docker stop "$name" >/dev/null
if revoke_logins_before_rollback;then echo '错误：缓存不可用时仍放行' >&2;exit 1;fi
echo '缓存不可用时拒绝继续回退 PASS；本轮未停止正式API'
