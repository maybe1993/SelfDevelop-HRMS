#!/usr/bin/env bash
# 仅在原服务器执行：当前运行镜像、断网临时容器、只读测试文件、不使用真实凭据。
set -euo pipefail
cd /opt/hrms
api_image=$(docker inspect hrms-api-1 --format '{{.Image}}')
expected_image=sha256:87de7fbae20678829b229e1c88dcb8e40bc8730f580487d0d0987b336bfd8bf7
if [ "$api_image" != "$expected_image" ]; then
  echo '运行版本已变化，请重新核对后再测试。' >&2
  exit 2
fi
date -Is
printf '本次测试镜像：%s\n' "$api_image"
docker run --rm --pull=never --network none --read-only \
  --tmpfs /tmp:rw,noexec,nosuid,size=64m --cpus 0.75 --memory 512m --pids-limit 128 \
  --cap-drop ALL --security-opt no-new-privileges \
  -e PYTHONDONTWRITEBYTECODE=1 \
  -e DATABASE_URL=postgresql+asyncpg://isolated:isolated@127.0.0.1:1/isolated \
  -e REDIS_URL=redis://127.0.0.1:1/0 \
  -e SECRET_KEY=isolated-test-only-not-a-real-key-000000 \
  -e CSRF_SECRET=isolated-test-only-not-a-real-key-111111 \
  -v /opt/hrms/apps/api/tests:/app/tests:ro \
  --entrypoint pytest "$api_image" /app/tests -q -p no:cacheprovider </dev/null
date -Is
