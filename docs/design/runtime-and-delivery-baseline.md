# 运行与交付基线

> **状态**：草案（待评审）
> **日期**：2026-10-05
> **关联**：`IDEA.md`（Docker 部署要求）、`docs/operations/environment-matrix.md`

> ⚠️ **本文档中所有命令均为「待执行」**。截至本文件撰写时，**服务器上尚未执行任何变更、未构建任何镜像、未部署任何服务**。实测事实见环境矩阵 §3.1。

---

## 1. Compose 拓扑（设计草案）

```yaml
# /opt/hrms/docker-compose.yml  —— 待执行
name: hrms

services:
  postgres:
    image: postgres:16-alpine
    restart: unless-stopped
    environment:
      POSTGRES_DB: ${POSTGRES_DB}
      POSTGRES_USER: ${POSTGRES_USER}
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}
      TZ: Asia/Shanghai
    command: >
      postgres
      -c shared_buffers=1GB
      -c work_mem=16MB
      -c max_connections=100
      -c timezone=Asia/Shanghai
    volumes: [pgdata:/var/lib/postgresql/data]
    networks: [hrnet]
    # 关键：不映射宿主端口，仅内部网络可达
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U ${POSTGRES_USER} -d ${POSTGRES_DB}"]
      interval: 10s
      timeout: 5s
      retries: 10
    deploy:
      resources:
        limits: { cpus: "2.0", memory: 3G }
    logging:
      options: { max-size: "10m", max-file: "3" }

  redis:
    image: redis:7-alpine
    restart: unless-stopped
    command: redis-server --maxmemory 512mb --requirepass ${REDIS_PASSWORD}
    networks: [hrnet]
    healthcheck:
      test: ["CMD", "redis-cli", "-a", "${REDIS_PASSWORD}", "ping"]
      interval: 10s
      timeout: 5s
      retries: 10
    deploy:
      resources:
        limits: { cpus: "0.5", memory: 768M }
    logging:
      options: { max-size: "10m", max-file: "3" }

  api:
    build: { context: ., dockerfile: infra/docker/api.Dockerfile }
    restart: unless-stopped
    env_file: [.env]
    depends_on:
      postgres: { condition: service_healthy }
      redis: { condition: service_healthy }
    networks: [hrnet]
    healthcheck:
      test: ["CMD", "curl", "-f", "http://localhost:8000/healthz"]
      interval: 30s
      timeout: 5s
      retries: 5
      start_period: 40s
    deploy:
      resources:
        limits: { cpus: "1.5", memory: 2G }
    logging:
      options: { max-size: "20m", max-file: "5" }

  worker:
    build: { context: ., dockerfile: infra/docker/api.Dockerfile }
    command: celery -A app.worker worker -Q default -c 2
    restart: unless-stopped
    env_file: [.env]
    depends_on: [postgres, redis]
    networks: [hrnet]
    deploy:
      resources:
        limits: { cpus: "1.0", memory: 2G }
    logging:
      options: { max-size: "20m", max-file: "5" }

  beat:
    build: { context: ., dockerfile: infra/docker/api.Dockerfile }
    command: celery -A app.worker beat
    restart: unless-stopped
    env_file: [.env]
    depends_on: [redis]
    networks: [hrnet]
    deploy:
      resources:
        limits: { cpus: "0.2", memory: 256M }

  web:
    build: { context: ., dockerfile: infra/docker/web.Dockerfile }
    restart: unless-stopped
    networks: [hrnet]
    deploy:
      resources:
        limits: { cpus: "0.2", memory: 128M }

  nginx:
    image: nginx:1.27-alpine
    restart: unless-stopped
    ports:
      # 宿主机 80 已被 nginx 占用，故使用 8080（待确认 D3）
      - "8080:80"
    volumes:
      - ./nginx.conf:/etc/nginx/conf.d/default.conf:ro
    depends_on: [api, web]
    networks: [hrnet]
    deploy:
      resources:
        limits: { cpus: "0.5", memory: 256M }
    logging:
      options: { max-size: "10m", max-file: "3" }

networks:
  hrnet:
volumes:
  pgdata:
```

### 1.1 端口规划（与既有服务避让）

| 端口 | 用途 | 状态 |
|---|---|---|
| 80 | 宿主机 nginx | **既有占用，不用** |
| 43000 | new-api 容器 | **既有占用，不用** |
| 5432 | 宿主机 PG（loopback） | **既有占用，不映射** |
| **8080** | 本系统 nginx 入口 | 规划中 |
| 内部 | postgres / redis / api | 仅容器网络 |

---

## 2. 部署前必做清单

```bash
# 1. 安装 compose 插件（实测缺失）
apt-get update && apt-get install -y docker-compose-plugin

# 2. 验证
docker compose version && docker ps

# 3. 创建部署目录（非 root 运行）
sudo useradd -m deploy 2>/dev/null || true
sudo mkdir -p /opt/hrms && sudo chown -R deploy:deploy /opt/hrms

# 4. 前置资源与冲突检查
df -h /; free -h; ss -tlnp | grep -E ':(80|43000|5432)\s' || true
```

**判定**：内存 >85% / 磁盘 >80% / 端口冲突 → 阻断部署。

---

## 3. Dockerfile 设计

### 3.1 api.Dockerfile（多阶段、非 root）

```dockerfile
# 多阶段构建，待执行
FROM python:3.12-slim AS builder
WORKDIR /build
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential libpq-dev && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt

FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=Asia/Shanghai LANG=C.UTF-8
RUN groupadd -r app && useradd -r -g app app \
 && apt-get update && apt-get install -y --no-install-recommends curl tzdata \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY --from=builder /install /usr/local
COPY . .
USER app
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
```

要点：
- 非 root 运行（`USER app`）
- 依赖锁定（`requirements.txt` 含版本）
- 禁 sourcemap / 禁调试模式
- `.dockerignore` 排除 `.git`、`node_modules`、`__pycache__`、`.env`

### 3.2 web.Dockerfile

```dockerfile
FROM node:22-alpine AS build
WORKDIR /web
COPY apps/web/package*.json ./
RUN npm ci
COPY apps/web/ .
RUN npm run build

FROM nginx:1.27-alpine
COPY --from=build /web/dist /usr/share/nginx/html
COPY infra/nginx/web.conf /etc/nginx/conf.d/default.conf
```

### 3.3 镜像标签策略

```
hrms-api:<git-sha>
hrms-web:<git-sha>
```
**不使用 `latest`**，保证可追溯与可回滚。

---

## 4. 环境变量与密钥

`.env.example`（**只含占位符**，待创建于仓库根）：

```bash
# ===== 数据库 =====
POSTGRES_DB=hrms
POSTGRES_USER=<待填写>
POSTGRES_PASSWORD=<待填写：生成强随机串，不入库>

# ===== Redis =====
REDIS_PASSWORD=<待填写>

# ===== 应用 =====
SECRET_KEY=<待填写：python -c "import secrets;print(secrets.token_urlsafe(48))">
DATABASE_URL=postgresql+asyncpg://<user>:<password>@postgres:5432/hrms
REDIS_URL=redis://:<password>@redis:6379/0
CORS_ORIGINS=<待填写>
TZ=Asia/Shanghai

# ===== 外部集成 =====
ATTENDANCE_IMPORT_CLIENT_ID=<待确认：外部系统分配>
ATTENDANCE_IMPORT_SECRET=<待确认：外部系统分配>
```

**规则**：
- `.env` 权限 `600`，仅存在于服务器 `/opt/hrms/.env`。
- 仓库只存 `.env.example`。
- 生产用 Docker Secrets。

---

## 5. 资源限额与容量

| 服务 | CPU | 内存 |
|---|---|---|
| postgres | 2.0 | 3G |
| redis | 0.5 | 768M |
| api | 1.5 | 2G |
| worker | 1.0 | 2G |
| beat | 0.2 | 256M |
| web | 0.2 | 128M |
| nginx | 0.5 | 256M |
| **合计** | **5.9** | **~8.4G** |

> CPU 上限合计 5.9 > 物理 4 vCPU（`ecs.e` 共享型）：靠限额实现节流，保证 `new-api` 不被饿死。
> 内存合计 ~8.4G，宿主机 14G，剩 ~5.6G 给 `new-api` + OS + 缓存。**内存是本机最需要保护的资源。**

### 磁盘治理（27G 可用）

| 增长点 | 治理 |
|---|---|
| 镜像 | `docker image prune -a --filter "until=168h"` 每日 |
| 容器日志 | json-file 轮转 10m×3 / 20m×5 |
| pgdata | 监控增长；考勤原始数据按年分区 |
| 附件 | 上传大小限制 + 冷数据归档 |
| 备份 | 保留 30 天，超期删除 |

```bash
# 每日清理（待配置为 cron/systemd timer）
docker image prune -af --filter "until=168h"
docker container prune -f
```

---

## 6. 架构兼容性风险

| 差异 | 风险 | 应对 |
|---|---|---|
| macOS **arm64** → 服务器 **x86_64** | 原生扩展（psycopg、cryptography）不兼容 | 镜像**只在服务器构建**；禁止同步本地虚拟环境/wheel |
| 时区 | 容器 UTC vs 业务 Asia/Shanghai | 所有服务 `TZ=Asia/Shanghai`；数据库 `timezone=Asia/Shanghai` |
| 大小写 | Linux 区分大小写 | import 与模块名统一小写 |
| 文件权限 | 容器 UID 与宿主不一致 | 附件卷统一 `uid:1000` |
| 行尾 | CRLF/LF 差异 | `.gitattributes` 强制 LF |

**禁止事项**：不得把本地 `.venv/`、`node_modules/`、`__pycache__/` 同步到服务器。

---

## 7. 数据库迁移

- **Alembic**，迁移仅在服务器执行（本地不执行）。
- 迁移前**自动备份**。
- 迁移脚本与数据修复脚本**分离**（`scripts/` 放修复）。
- DDL 锁表风险：生产用 `CONCURRENTLY`/分批，低峰执行。
- 回滚要求：每个迁移需有 `downgrade()`。

```bash
# 待执行
docker compose exec -T postgres pg_dump -U $POSTGRES_USER $POSTGRES_DB > backup_$(date +%F).sql
docker compose run --rm api alembic upgrade head
docker compose exec api alembic current
```

---

## 8. CI（GitHub Actions）

| 作业 | 位置 | 说明 |
|---|---|---|
| lint / typecheck | 本地或 CI | 快速门禁 |
| unit | 本地或 CI | 纯函数单测 |
| integration | **服务器容器** | 需 PostgreSQL |
| contract | 服务器容器 | OpenAPI 冻结 |
| e2e | **服务器容器** | Playwright |
| security | 服务器容器 | 依赖漏洞、越权用例 |
| image build | 服务器 | 生成 `hrms-*:<sha>` |

> **测试在服务器执行的落地方式**（待确认）：建议 **GitHub Actions 自托管 runner 注册到测试服务器**，使 CI 直接在该机容器中运行测试，符合"测试在测试环境完成验证"。

**分支保护**：`main` 禁止直接推送；CI 全部通过方可合并。

---

## 9. 可观测性

**日志**：结构化 JSON，含 `request_id`/`user_id`/`trace_id`。
**禁止记录**：口令、完整身份证、完整银行号、完整金额明细。

```
❌ {"password":"abc123"}  {"id_card":"310101199001011234"}
✅ {"user_id":42,"action":"payroll.lock","result":"ok"}
```

**健康检查**：
- `/healthz` — liveness（进程存活）
- `/readyz` — readiness（数据库/Redis 可达）

**告警**：容器重启 > 3 次/小时、磁盘 > 80%、内存 > 85%、健康检查失败、`new-api` 受影响 → 告警。

---

## 10. 备份与恢复

| 项 | 策略 |
|---|---|
| 全量 | 每日 `pg_dump` + gzip |
| 增量 | WAL 归档 |
| 保留 | 30 天 |
| 存放 | 本地 + 异地（加密） |
| RPO | ≤ 24 小时（建议值，待确认 D5） |
| RTO | ≤ 2 小时（建议值） |

> **强制要求**：必须**实测一次完整恢复演练**并记录。未演练的备份等于没有备份。

```bash
# 恢复演练（待执行）
gunzip -c backup_2026-10-05.sql.gz | docker compose exec -T postgres psql -U $POSTGRES_USER hrms_restore_test
docker compose exec -T postgres psql -U $POSTGRES_USER -d hrms_restore_test -c "SELECT count(*) FROM employee;"
```

---

## 11. 发布与回滚

```bash
# 发布（待执行）
cd /opt/hrms && git pull
docker compose build
docker compose up -d
docker compose ps && curl -fsS http://localhost:8080/healthz
```

**健康判据**：所有容器 `healthy` + `/healthz` 200 + 冒烟测试通过。

**回滚**：镜像按 git-sha 标签 → `docker compose up -d` 指定上一个 sha 即可。
> 前提：迁移必须**向前兼容**，保证旧代码能连新库。

---

## 12. 风险登记

| # | 风险 | 概率 | 影响 | 缓解 | 状态 |
|---|---|---|---|---|---|
| 1 | 共享 CPU 抢资源影响 `new-api` | 中 | 高 | 容器 CPU 限额 + 低峰算薪 | 待实施 |
| 2 | 磁盘 27G 耗尽 | 中 | 高 | 日志轮转 + 清理 + 告警 | 待实施 |
| 3 | compose 插件缺失 | **确定** | 高 | 部署前安装 | **待处理** |
| 4 | arm64/x86_64 不兼容 | 中 | 中 | 镜像只在服务器构建 | 已定规范 |
| 5 | 影响既有业务 | 低 | 高 | 端口/卷/内存全部隔离 | 待实施 |
| 6 | 单点故障 | 高 | 中 | 测试环境可接受 | 已知 |
| 7 | 凭据泄漏 | 中 | 高 | `.gitignore` + 扫描 + 轮换 | 已实施 |
| 8 | 备份未验证 | 中 | 高 | 强制恢复演练 | 待执行 |
| 9 | iptables 全开 | 中 | 高 | 收紧云安全组 | 待确认 D2 |
| 10 | root 口令已暴露 | 确定 | 中 | 改密钥 + 轮换 | 待确认 D1 |