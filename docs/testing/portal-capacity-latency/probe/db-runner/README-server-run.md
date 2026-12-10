# UAT-02 数据库计时服务器运行包

本包适配原四核 `run-asgi-matrix.py`，复用原数据、驱动、三层请求关联和作业标签清理。探针和校验器来自 `codex/uat02-db-timing` 的 `5b8abf7e`。以该包的 `SHA256SUMS` 校验，独立保留已有 ASGI 结果和脚本。若从上一包重建，使用 `asgi-db-runner.patch`，补丁前三个文件的基线指纹保存在 `BASE-SHA256SUMS`，之后用本提交的两个新增探针脚本补齐。入口仍叫 `run-asgi-matrix.py`。

## 启动

等整套验证、工资专项及其他负载终止，由主代理确认同一四核服务器空闲。将完整包解压到服务器空的 `/opt/hrms-release-backups/uat02-db-timing-a055a582-r1`，由执行账号所有，权限为 0700。已有轮号则先核对状态和残留，再换新轮号。脚本持有原排他锁 `/tmp/hrms-candidate-check.lock`。

```sh
cd /opt/hrms-release-backups/uat02-db-timing-a055a582-r1
sha256sum -c SHA256SUMS
python3 run-asgi-matrix.py --approved-window
```

上面的命令仅做两人六轮正控。需要在正控通过后同轮继续测 20 人档时，在新目录用下列命令替代最后一行。入口重新准备自己的隔离资源，不接用其他轮的数据库或会话。

```sh
python3 run-asgi-matrix.py --approved-window --matrix
```

作业本身不读取或调用正式容器。两份 API 与原 PostgreSQL、Redis、Web、Nginx 均按镜像 ID 固定，API 用户为原来的 `app`，作业使用 Docker 内网，没有主机映射端口。随机隔离凭据和普通员工会话留在私有环境文件或隔离驱动容器的 tmpfs。

## 回执

| 回执 | 实际检查 |
| --- | --- |
| `source-and-static.json`、`synthetic-preparation.json` | 两版来源、冻结镜像内无网络静态预检、合成资料计数。这里的 PASS 仅表明准备完成。 |
| `calibration-verdict.json`、`calibration-result.json`、`calibration-round-status.json` | 同两名合成员工在两版各正常登录一次，共四次。给候选版重建六轮 API，只对候选测 12 条申请页 GET。每轮留同请求编号、关闭或单次延时、结果核对、隔离数据前后等值及清理过程。 |
| `pilot/c1/correlated.json`、`matrix/c20/correlated.json`、`db-performance-{a,b}.json` | 只有带 `--matrix` 且正控成功才会生成。重新建两版无正控实例，同源两人先导 8 次，并正常登录 200 人两版合计 400 次。每版 800 条申请页测量加两条同进程申请先导；按原请求编号分段后汇总最慢 40 条。 |
| `performance.json`、`matrix/c20/cpu-{before,after}.json` | 原 HTTP P95、CPU 限流及资源回执。严格小于 500ms 是另一个指标，已采到完整数据时也可能是 `OVER_LIMIT`。 |
| `phase.json`、`cleanup.json`、进程退出码 | 退出目标是本作业精确标签的资源清除、私有环境及会话销毁。异常退出须保留日志和中间回执。 |

中断时先查该轮进程、共享锁、终态和旧轮标签。确认旧进程结束后，仅清理精确标签匹配的旧环境和旧轮私有文件，用新轮号重新开始。替换 `r1` 时同步替换标签后缀。原日志、环境和响应资料不作为公开回执转交。

当前只是执行包准备与静态检查。尚未上传、执行冻结镜像内预检、创建服务器隔离资源、跑正控或启动 20 人测量。
