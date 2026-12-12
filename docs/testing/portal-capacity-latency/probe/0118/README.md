# 0118 员工本人申请分页并发检查模板

状态为 `STAGED_NOT_RUN`。模板按 `f831c88a` 的迁移 `0118_scheme_daily_hours` 准备，待主代理取得最终受测版本的整套通过回执并生成版本锁。每档均为 200 名合成员工、四轮、800 条计时读取，另有两条先导。20 人档每轮分十批，批间隔 100 毫秒。200 人档每轮同时放行 200 人。目标为每档 HTTP P95 严格小于 500 毫秒。

## 冻结受测版本

同版整套检查完成后，主代理选定该次的 `source-manifest.json` 和已核对的 `candidate-run.json`。在模板目录离线生成一份运行包。

```sh
sha256sum --strict -c SHA256SUMS &&
  PYTHONDONTWRITEBYTECODE=1 python3 freeze-target.py \
    --source-manifest '/path/to/frozen/source-manifest.json' \
    --candidate-receipt '/path/to/verified/candidate-run.json' \
    --output '/path/to/new/uat02-0118-bound'
```

生成器只读两份静态文件，写入 `target-lock.json` 和新运行包的 `SHA256SUMS`。锁定文件记录完整提交、清单条数与 SHA-256、关键文件摘要、整套回执 SHA-256，以及 API、Web 和已测网页构建镜像的完整 ID。两档使用同一份生成结果。

## 服务器执行前提

- 四核 Linux、本地 Docker、可读的 cgroup v2、GNU `sha256sum` 和未启用优化的 Python 3。镜像均需已在服务器本机，PostgreSQL、Redis 和 Nginx 继续使用冻结编排核对通过的固定镜像。
- 候选目录位于 `/opt/hrms-release-backups`，`runner.exit` 为 `0`。入口复核 API 和 Web 各自的镜像审计、完整测试回执及网页产物，并核对镜像标签、摘要和清理证据。API 完整检查须含 `development`、`production` 两种设置和原有 `2g` 测试内存档位。隔离空库迁移前确认 API 镜像的唯一头版本为 `0118_scheme_daily_hours`。
- 主代理确认当前没有整套检查、构建或其他负载争用后，才传入 `--approved-window`。以同一服务器账号与整套检查共用 `/tmp/hrms-candidate-check.lock`。锁被占用时退出。20 人档取得终态、资源清理完成且空闲条件仍满足后，再运行 200 人档。

把同一份运行包分别复制到两个新目录，目录所有者为执行账号，权限 `0700`。把 `REV8` 换成锁定提交的前 8 位。已有批次目录留存，复测新建轮号目录。

```sh
cd /opt/hrms-release-backups/uat02-REV8-baseline-c20-r1
sha256sum --strict -c SHA256SUMS &&
  PYTHONDONTWRITEBYTECODE=1 python3 run-baseline.py --approved-window --concurrency 20
```

```sh
cd /opt/hrms-release-backups/uat02-REV8-baseline-c200-r1
sha256sum --strict -c SHA256SUMS &&
  PYTHONDONTWRITEBYTECODE=1 python3 run-baseline.py --approved-window --concurrency 200
```

## 场景和资源

新建的隔离空库使用 200 名合成员工、2400 条本人申请和 4000 条旧日报。员工使用普通权限和独立 Cookie 登录。单独以只读查询生成预期结果，核对登录仅改变各自的 `last_login_at`。采样保留超时、非 200、内容错误和日志关联缺失。

| 组件 | CPU 与内存上限 |
| --- | --- |
| PostgreSQL | 1 核、850 MB，`shared_buffers=64MB`、`max_connections=100` |
| API | 1.5 核、768 MB |
| Nginx | 0.5 核、128 MB |
| 驱动 | 0.5 核、512 MB |
| Redis | 0.1 核、128 MB |
| Web | 0.05 核、128 MB |

CPU 权重为 64。沿用 API、Web 和 Nginx 镜像默认命令，Nginx 以只读方式挂载冻结原配置。采用原连接池和原生日志，保留驱动、容器及宿主机资源记录。隔离网络不发布宿主机端口，数据库和会话使用临时内存文件系统。凭据、Cookie 和原始日志仅保留在本次服务器私有环境，凭据、场景文件和临时资源按本轮标签清理。正式容器仅以 Docker 只读查询核对身份、镜像、启动时间和运行状态。

## 结果核对

- 用 `source-and-images.json` 的 `target_lock_sha256` 和镜像 ID 核对两档同版，`isolation.json` 核对实际运行命令、入口配置和首页读回。
- `login-and-baseline.json`、`pilot/database-readback.json` 和 `matrix/database-readback.json` 记录实际登录和业务表指纹，核对读取前后资料一致。指纹包括工资方案表 `salary_scheme`。
- `pilot/correlated.json` 和 `matrix/correlated.json` 逐条核对 HTTP 200、本人申请编号、标题、类型、状态、分页条数及总数，并对照同员工前次有效响应。用 `X-Request-ID` 一一对应客户端、Nginx、应用的原生记录。测量从客户端开始发送到读完响应，建连单独记录。每轮的 P95、驱动发送排队和 `resources.json` 保留供复核。
- `verdict.json`、`phase.json`、`runtime-shutdown.json`、`formal-read-only-before.json`、`formal-read-only-after.json`、`cleanup.json` 和进程实际退出码一起核对。业务、采样、关联、原资料和容器身份全部核对一致，再按整档 800 条的 P95 判读 `PASS` 或 `OVER_LIMIT`。测量闭环 `COMPLETE` 的作业可以返回 `OVER_LIMIT`。仅整理去敏报告时保留原件摘要及失败范围，原日志留在服务器。

两档的 P95、资源和清理回执待服务器执行。本包仅覆盖本人申请分页读取。Safari 首屏和月考勤并发以各自的验收证据为准。
