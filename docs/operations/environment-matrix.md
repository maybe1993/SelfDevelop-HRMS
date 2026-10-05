# 环境矩阵

> **状态**：草案（待评审）
> **日期**：2026-10-05
> **关联**：`docs/project-master-plan.md`、`IDEA.md`（项目要求）

---

## 0. 核心约束（用户明确要求）

> **"部署和测试都放到服务器身上，不要在本地做服务部署导致本地环境不干净"**

因此本地环境**不是**开发环境，而是**纯编辑环境**。这条约束不可协商，下表逐项落实。

---

## 1. 环境总览

| 环境 | 用途 | 地址 | 数据 | 部署方式 |
|---|---|---|---|---|
| **本地** | 写代码、写文档、静态检查、纯函数单测 | 无（不启动服务） | 合成/无 | **不部署任何服务** |
| **测试环境** | 集成验证、测试环境部署验证 | `47.103.70.98` | 合成测试数据 | Docker / docker compose |
| 预发布 | `待确认` | `待确认` | `待确认` | 同生产 |
| 生产 | `待确认` | `待确认` | 真实数据 | Docker / docker compose |

---

## 2. 本地环境（硬约束）

### 2.1 允许

- 编辑代码、文档、配置模板。
- 运行静态检查：类型检查、lint、格式检查。
- 运行**纯函数单元测试**（不需数据库、不监听端口）。
- Git 操作、`gh` 命令。
- 编辑 `.env.example` 等占位符模板。

### 2.2 禁止（违反即视为污染环境）

| 禁止项 | 说明 |
|---|---|
| 启动任何监听端口的服务 | 含 dev server、API server、数据库 |
| 安装 Docker / Docker Desktop | 会引入虚拟机与后台进程 |
| 安装 PostgreSQL / MySQL / Redis | |
| 创建容器 / 镜像 / 卷 | |
| 在本地跑迁移（Alembic upgrade） | 会生成本地库文件 |
| 在本地跑集成测试 / E2E | 需真实数据库与服务 |
| 持有真实员工数据或生产凭据 | |
| 提交 `.env`、备份、导出文件 | 已有 `.gitignore` 拦截 |

> **原因**：本地混装服务会与用户其他项目冲突、残留后台进程、污染系统端口与磁盘，且与"测试在服务器完成验证"的要求冲突。

### 2.3 本地验证 vs 服务器验证

| 验证类型 | 本地 | 服务器 |
|---|---|---|
| 类型检查 / lint | ✅ | 可选 |
| 纯函数单测 | ✅ | ✅ |
| 数据库集成测试 | ❌ | ✅ |
| API 契约测试 | ❌ | ✅ |
| E2E | ❌ | ✅ |
| 性能压测 | ❌ | ✅ |
| 镜像构建 | ❌（无 Docker） | ✅ |
| 部署验证 | ❌ | ✅ |

### 2.4 架构差异注意事项

| 差异 | 影响 | 应对 |
|---|---|---|
| 本地 macOS **arm64**，服务器 **x86_64** | 原生扩展、预编译二进制可能不兼容 | 镜像**一律在服务器构建**；不使用本地 wheel/二进制产物 |
| 文件系统大小写 | macOS 默认不区分，Linux 区分 | import 名称统一小写 |
| 路径分隔符 | `/` vs `\` | 代码内统一用 `pathlib` |
| 时区/locale | 本地时区可能不同 | 容器内固定 `TZ=Asia/Shanghai`，locale 统一 UTF-8 |
| 行尾符 | macOS 可能不自动转换 | `.gitattributes` 统一 LF |

---

## 3. 测试环境（47.103.70.98）

### 3.1 实测基线（2026-10-05 只读巡检）

| 项 | 值 |
|---|---|
| OS | Ubuntu 24.04.2 LTS / 内核 6.8.0-63 |
| 规格 | `ecs.e-c1m4.xlarge`（经济型，**共享 CPU**，cn-shanghai） |
| CPU | 4 vCPU Intel Xeon Platinum，load 0.05 |
| 内存 | 14 GiB（10 GiB 空闲）+ 4 GiB swap |
| 磁盘 | `/` 40G，已用 11G，**可用 27G**；inode 已用 6% |
| Docker | 29.1.3（overlayfs，cgroup=systemd） |
| **compose** | ❌ **未安装（部署前必装）** |
| 既有容器 | `new-api-for-dev`（Up 10 days，43000→3000） |
| 既有服务 | 宿主机 nginx(:80)、宿主机 PostgreSQL 16(loopback:5432) |
| 防火墙 | firewalld inactive，iptables INPUT policy ACCEPT（依赖云安全组） |

### 3.2 与既有服务的隔离（必须遵守）

| 资源 | 既有占用 | 本系统规划 | 约束 |
|---|---|---|---|
| 端口 80 | 宿主机 nginx | **不使用 80** | 对外入口另选端口（如 8080） |
| 端口 43000 | new-api 容器 | **不使用** | |
| 端口 5432 | 宿主机 PG（loopback） | 容器内网 PG，不映射宿主端口 | 仅 compose 内部网络可达 |
| 内存 | new-api 约 100MB | 新栈**合计 ≤ 8 GiB** | 每个容器设 `mem_limit` |
| CPU | new-api | 新栈限额合计 ≤ 4.5（共享 CPU，靠限额节流） | 每个容器设 `cpus` |
| 磁盘 | 11G 已用 | 新栈 ≤ 8 GiB | 日志轮转 + 定期清理 |

> **共享 CPU 风险**：`ecs.e-*` 为共享型，无性能承诺。若新栈负载升高，可能影响 `new-api` 响应。**所有容器必须设 CPU 限额**，且算薪等重任务安排在低峰。

### 3.3 部署前必做清单

```bash
# 1. 安装 docker compose 插件（缺失则无法满足 IDEA.md 的 compose 要求）
apt-get update && apt-get install -y docker-compose-plugin

# 2. 验证
docker compose version && docker ps

# 3. 创建专用部署目录与用户（避免 root 直跑）
mkdir -p /opt/hrms && chown -R deploy:deploy /opt/hrms

# 4. 确认磁盘与端口无冲突
df -h / && ss -tlnp | grep -E ':(80|43000|5432)\s' || true
```

### 3.4 数据

- 仅**合成/脱敏测试数据**，不含真实员工信息。
- 考勤数据用**模拟外部系统**导入，验证导入接口。
- 每周重建（`docker compose down -v` 后重新初始化），避免测试垃圾累积。

### 3.5 部署前后强制资源检查

**每次部署前后必须执行并记录**（多环境共用主机的通病）：

```bash
# 前置检查
docker stats --no-stream --format '{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}'
free -h; df -h /; df -i /; docker system df

# 部署
cd /opt/hrms && docker compose up -d

# 健康验证
docker compose ps && curl -fsS http://localhost:<port>/healthz

# 后置检查（对比前置，确认未挤占既有服务）
docker stats --no-stream --format '{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}'
curl -fsS http://localhost:43000/ >/dev/null && echo "new-api 仍正常" || echo "警告：new-api 受影响"
```

**判定阈值**：内存使用 > 85%、磁盘 > 80%、inode > 80%、`new-api` 健康检查失败 → **阻断发布**。

---

## 4. 凭据管理

| 环境 | 存放位置 | 规则 |
|---|---|---|
| 本地 | `local-secrets.local.md`（gitignored） | 绝不入库 |
| 测试服务器 | `/opt/hrms/.env`，权限 `0600` | 不入仓库；仓库只存 `.env.example` |
| 生产 | Docker Secrets / 密钥管理 | 同上 |

**强制检查**（提交前）：

```bash
git diff --cached --name-only | grep -E "\.env$|\.sql$|\.csv$|\.xlsx$|secret|password|key|backup|local-secrets"
```

推送后用 `gh api` 读回远程内容复核，确认无凭据泄漏。

**轮换**：应用凭据每 90 天或人员变动时轮换；服务器 root 口令已明文使用过，**建议改密钥登录并轮换**。

---

## 5. 环境晋级

```
测试环境（合成数据，Docker）
   │  准入门禁：功能测试通过 + E2E 通过 + 性能达标 + 安全检查通过 + 评审通过
   ▼
预发布（待确认，真实数据副本，Docker）
   │  准入门禁：与生产同构验证 + 迁移演练 + 备份恢复演练
   ▼
生产（真实数据，Docker）
```

> IDEA.md 要求"测试部署在测试环境完成验证"与"统一 Docker 方式"已满足。
> 预发布/生产地址与规格 `待确认`，需用户提供。

---

## 6. 已知风险

| # | 风险 | 影响 | 缓解 | 状态 |
|---|---|---|---|---|
| 1 | docker compose 未安装 | 无法按要求部署 | 部署前安装 | 待处理 |
| 2 | 共享 CPU 经济型规格 | 算薪高峰影响 new-api | 容器 CPU 限额 + 低峰调度 | 待实施 |
| 3 | 磁盘仅 27G | 空间耗尽 | 日志轮转 + 镜像清理 + 告警 | 待实施 |
| 4 | iptables 全开、无防火墙 | 暴露面大 | 依赖云安全组 + 仅暴露一个端口 | 待确认 |
| 5 | root 口令明文使用过 | 安全风险 | 改密钥登录 + 轮换 | 待用户决定 |
| 6 | arm64/x86_64 差异 | 本地产物不兼容 | 镜像只在服务器构建 | 已纳入规范 |
| 7 | 单点故障（无冗余） | 服务中断 | 测试环境可接受；生产需评估 | 待确认 |
| 8 | 无 CI 远程运行器 | 集成/E2E 无法自动跑 | 需配置自托管 runner | 待实施 |