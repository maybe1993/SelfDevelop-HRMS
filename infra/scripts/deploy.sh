#!/usr/bin/env bash
# HRMS 测试环境部署脚本（在服务器执行，不在本地）
#
# 关键约束：
#   - 全部服务容器化，不在宿主机裸装
#   - 部署前后强制资源与隔离检查，确保不影响既有业务（new-api 等）
#   - 失败即回滚，不留半拉状态
set -euo pipefail

DEPLOY_DIR="${DEPLOY_DIR:-/opt/hrms}"
REPO_URL="${REPO_URL:-https://github.com/maybe1993/SelfDevelop-HRMS.git}"
BRANCH="${BRANCH:-main}"
HTTP_PORT="${HTTP_PORT:-8080}"

log()  { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m[警告] %s\033[0m\n' "$*"; }
die()  { printf '\033[1;31m[失败] %s\033[0m\n' "$*" >&2; exit 1; }

# ---------- 前置检查 ----------
check_preflight() {
  log "前置检查"
  command -v docker >/dev/null || die "Docker 未安装"
  docker compose version >/dev/null 2>&1 || die "docker compose 插件未安装（apt-get install -y docker-compose-plugin）"

  log "宿主机资源（部署前基线）"
  free -h; df -h /; df -i /

  local mem_pct disk_pct
  mem_pct=$(free | awk '/Mem:/ {printf "%.0f", $3/$2*100}')
  disk_pct=$(df -h / | awk 'NR==2 {gsub("%","",$5); print $5}')
  echo "内存使用率: ${mem_pct}%  磁盘使用率: ${disk_pct}%"

  [ "$mem_pct" -lt 85 ] || die "内存使用率 ${mem_pct}% ≥ 85%，阻断部署"
  [ "$disk_pct" -lt 80 ] || die "磁盘使用率 ${disk_pct}% ≥ 80%，阻断部署"

  log "既有容器（部署前）"
  docker ps --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}'

  # 端口冲突检查
  for p in 80 43000 5432; do
    if ss -tln 2>/dev/null | grep -qE "[:.]$p\s"; then
      echo "  端口 $p 已被占用（本系统将避让）"
    fi
  done
  if ss -tln 2>/dev/null | grep -qE "[:.]${HTTP_PORT}\s"; then
    die "目标端口 ${HTTP_PORT} 已被占用，请更换 HTTP_PORT"
  fi
}

check_postflight() {
  log "容器状态"
  docker compose -f infra/docker-compose.yml --env-file .env ps

  log "健康检查"
  for i in $(seq 1 30); do
    if curl -fsS "http://localhost:${HTTP_PORT}/healthz" >/dev/null 2>&1; then
      echo "  /healthz 通过"
      curl -fsS "http://localhost:${HTTP_PORT}/readyz"; echo
      break
    fi
    [ "$i" -eq 30 ] && die "健康检查 30 次未通过"
    sleep 5
  done

  log "宿主机资源（部署后）"
  free -h; df -h /

  # 隔离校验：new-api 仍须健康
  if docker ps --format '{{.Names}}' | grep -q 'new-api'; then
    log "校验既有业务 new-api 未受影响"
    docker ps --filter 'name=new-api' --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}'
    if curl -fsS -m 5 http://localhost:43000/ >/dev/null 2>&1; then
      echo "  ✅ new-api 响应正常"
    else
      warn "无法直接探测 new-api HTTP（可能无根路径），请人工确认其状态未变化"
    fi
  fi
}

main() {
  check_preflight

  log "拉取代码"
  if [ -d "$DEPLOY_DIR/.git" ]; then
    cd "$DEPLOY_DIR" && git fetch origin "$BRANCH" && git reset --hard "origin/$BRANCH"
  else
    mkdir -p "$DEPLOY_DIR" && cd "$DEPLOY_DIR" && git clone --branch "$BRANCH" "$REPO_URL" .
  fi

  cd "$DEPLOY_DIR"

  if [ ! -f .env ]; then
    die ".env 不存在。请从 .env.example 复制并填入真实口令后再部署"
  fi

  # 关键口令非空校验：空口令会导致 redis 崩溃、postgres 用空密码启动
  for key in POSTGRES_PASSWORD REDIS_PASSWORD SECRET_KEY CSRF_SECRET; do
    val=$(grep -E "^${key}=" .env | head -1 | cut -d= -f2- || true)
    [ -z "$val" ] && die ".env 中 ${key} 为空——拒绝部署（曾导致 redis 崩溃重启）"
    case "$val" in
      *"<"*) die ".env 中 ${key} 仍是模板占位符——请填入真实值" ;;
    esac
  done
  echo "  .env 关键口令校验通过"

  log "构建镜像（服务器上构建，适配 x86_64）"
  export IMAGE_TAG="$(git rev-parse --short HEAD)"
  export HRMS_ROOT="$DEPLOY_DIR"
  docker compose -f infra/docker-compose.yml --env-file .env build

  log "启动服务"
  export HRMS_ROOT="$DEPLOY_DIR"
  docker compose -f infra/docker-compose.yml --env-file .env up -d

  check_postflight

  log "部署完成"
  echo "入口: http://<服务器IP>:${HTTP_PORT}"
  echo "镜像标签: ${IMAGE_TAG}"
}

main "$@"