# 本人申请分页 B–C 分段诊断

2026 年 12 月 10 日四核复验中，候选 `a055a582` 的 20 人档以客户端 HTTP 最慢 40 条为样本，原应用 B–C 中位耗时 583.49ms、P95 748.611ms。这一段含进入业务读路径后的多类等待，需在同一请求上进一步测量。

隔离入口 `asgi-db-timing.py` 复用 A–F 探针和原请求编号。探针只在特殊隔离入口进程里挂接 SQLAlchemy 引擎。原应用源码、连接池配置、正常入口、请求和响应保持。探针只给 `GET /api/v1/my/requests/page` 建立上下文，登录、就绪探查、后台任务不会主动建立采样上下文。输出含固定路由、请求编号、时间差、计数和正控验证字段。SQL、参数、口令、Cookie、正文和员工字段不进入探针输出。应用原有日志权限沿用私有作业目录。

| 记录 | 实际边界 |
| --- | --- |
| `queue_wait` | SQLAlchemy 2.0.36 的异步池容量已满且实际走等待分支、连接队列入点为空时，队列 `get` 到返回的经过时间，包含协程唤醒 |
| `checkout_excluding_queue` | `Engine.raw_connection()` 至返回，扣去其内的排队时间，覆盖新连接、池检查、预检和事件开销 |
| `cursor_execute_excluding_checkout` | 成对 `before_cursor_execute` / `after_cursor_execute` 边界内时间，从同一请求的游标区间去除取连接区间 |
| `other` | 在 B–C 内扣除取连接和游标执行区间的并集，包含应用处理、会话和事务收尾、游标钩子外的驱动活动及调度等待 |

SQLAlchemy 在实例化实际数据库连接时调用 `Engine.raw_connection()`，即使第一次取连接是由 ORM 的查询隐式触发。游标事件从实际执行边界开始；探针要求第一次取连接结束后才进入第一次业务游标执行，首次查询触发的取连接据此单独计时。连接建立、自检等期间的数据库活动留在取得连接内。游标执行段包含驱动准备、往返和事件循环调度，不能视为 PostgreSQL 服务端 SQL 执行时间。所有区间裁剪在同一请求 B–C 内，按并集处理重叠。出现意外区间重叠、首查顺序异常、缺事件、请求失败、缓冲溢出或版本不符，证据需复核。源依据见 [SQLAlchemy Engine](https://raw.githubusercontent.com/sqlalchemy/sqlalchemy/rel_2_0_36/lib/sqlalchemy/engine/base.py)、[连接池分支](https://raw.githubusercontent.com/sqlalchemy/sqlalchemy/rel_2_0_36/lib/sqlalchemy/pool/impl.py)和[异步队列](https://raw.githubusercontent.com/sqlalchemy/sqlalchemy/rel_2_0_36/lib/sqlalchemy/util/queue.py)。

## 服务器预检和两人正控

等待整套验证、工资专项及其他并发作业退出，由主代理确认四核空闲窗口。沿用原 20 人矩阵的固定 API、PostgreSQL、Redis、Nginx、驱动和 CPU / 内存配置，以及合成资料、容器标签、Docker 内网、无主机端口条件。在每个隔离 API 容器中只读挂载本文件旁的两个探针脚本到 `/app/asgi-db-timing.py` 和 `/app/asgi-latency.py`，使用原容器用户 `app`。以 `python3` 作为入口，按下列参数启动。两个冻结 revision 的 `app.main` 和 `app.core.db` 指纹一致。

```sh
python3 /app/asgi-db-timing.py --isolated \
  --app-main-sha256 a02ec98f9e3ba91cf0a6797773eb9f1b6a673ddbd9be9f93a035c8cfc6307602 \
  --app-db-sha256 9e3f58ef46a3a9a6b823f74992971c869888bd4824c90cfa1d013af3003315f9
```

1. 先在冻结镜像执行相同参数加 `--check-only`，检查依赖版本、两个模块来源指纹、旧探针字节和中间件钩子编译。预检不导入应用入口、不启动监听、不访问数据库。
2. 沿用原两人 ASGI 正控作业的逐段重建容器方式。只在候选版做六轮，两名员工用普通登录会话，依次串行读取同一申请页。首轮 `baseline` 和末轮 `off` 不传 `--control`。中间四轮分别传 `--control queue`、`--control checkout`、`--control cursor`、`--control other`。每轮新建原配额的隔离 API 实例，确保同一项目的网络、库、Redis、写前/后表核对和场景相同；保持人员和读取顺序。正控每个实例只在第一条合格请求对应测量边界内异步暂停一次约 50ms。队列正控刻意在第一次读取队列处插入等待，只用于核实归桶，不证明自然负载产生队列等待。数据库中的业务数据和请求结果不得变化。
3. 每轮先完成客户端、Nginx 和应用三层编号关联，把合并结果保存在该轮 `correlated.json`。优雅停机后同时收集两种探针汇总，在私有作业目录把 `portal-asgi-timing` 行、原汇总和 `portal-db-timing-summary` 行保存到该轮 `api.jsonl`。完整保留原隔离作业的前后数据库指纹和收尾证据。每个阶段只有两条申请页 GET，以六个阶段名为目录（`baseline`、`queue`、`checkout`、`cursor`、`other`、`off`）。末轮无正控后核对开关和回执。
4. 从隔离作业的去敏回执执行下列检查。每轮两条匹配共 12 条。控制请求相应区间至少达到 47ms，且较同员工两轮关闭延时的最大值增加至少 35ms。四种控制项必须各只出现一次，仍须核对所有业务内容、原中间件计时和四段加和。若段落没有达到门槛，保留失败记录并复核原资源争用，禁止当作通过。

```sh
python3 inspect-db-timing.py calibration "$uat02_db_calibration_dir"
```

## 20 人复测

通过两人正控和关控检查后，新建两版均不含 `--control` 的探针实例，沿用原 20 人分批和 `a,b,b,a,b,a,a,b` 顺序。保持 200 名合成员工资料，两人先导、每波分十批、每批放行 20 人。每版仍要拿到 800 个矩阵请求及同进程两条申请先导记录。先导月报由原三层检查保留。两种探针汇总只在优雅停机后输出，收集时包含新增的 DB 汇总，按 API 实例拆成各自的 `api-a.jsonl` 和 `api-b.jsonl`。沿用原隔离作业记录登录、资料投影、CPU、限流和清理。

```sh
for uat02_side in a b; do
  python3 inspect-db-timing.py matrix \
    --target "$uat02_side" \
    --pilot-correlated "$uat02_db_run_dir/pilot/c1/correlated.json" \
    --timing "$uat02_db_run_dir/api-$uat02_side.jsonl" \
    --correlated "$uat02_db_run_dir/matrix/c20/correlated.json"
done
```

完整结果按客户端 HTTP 最慢 40 条的同一批请求做逐段中位数、P95 和操作计数。公布两版同配额 CPU/限流和原 HTTP P95 后再解释 B–C 的主要段落。探针完整性、延时归桶和 HTTP 门槛分别核对；如果新增探针显著改变原 HTTP 或 B–C 分布，先保留结果并复核测量干扰。本次只准备 20 人的 B–C 诊断。

2026 年 12 月 10 日准备阶段仅做静态检查和来源比对。两人正控、隔离复测和实际性能结论待服务器空闲窗口。
