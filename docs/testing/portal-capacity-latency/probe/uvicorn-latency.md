# UAT-02 员工申请协议层测量

上一轮候选版 200 人并发时，同一批最慢 40 次读取的应用原计时中位数为 87.379 毫秒。代理完整上游响应头耗时扣掉建连与 ASGI A→D 后，余量中位数为 1,553.147 毫秒。本轮探针用于核对 Uvicorn 请求头解析、任务调度和提交响应头各占多少时间。前轮证据属于原对照 `50ce0d5f` 和原候选 `a055a582`。重查同一问题先保留原两版，换用更新应用时单独记录全量 revision、镜像和来源。 [前轮矩阵](../asgi-matrix-20261210/README.md)

## 点位

| 点位 | 实际观察 |
| --- | --- |
| R | Uvicorn 收到最终触发请求头解析完成的那次 `data_received` 回调，进入解析前 |
| P | httptools 触发 `on_headers_complete` |
| Q | Uvicorn 即将调用 `create_task`，含复用连接遇到流水线请求的路径 |
| S | 已调度的请求进入 Uvicorn ASGI 调用 |
| A–F | 延续原 ASGI 探针，其中 A 为外层入口，D/E 为转交响应头的前后 |
| H0 | 完整状态行及响应头序列化后，即将调用原来的 `transport.write` |
| H1 | 同一个 `transport.write` 返回 |

R 是含最后一段请求头的运行时回调时间。如果头跨多次回调，R→P 覆盖最后一次回调中的解析部分。S→A 包含 Uvicorn 到外层 ASGI 探针之间的调用，D→H0 包含服务器发送前的流控、状态处理、访问日志和序列化。H0→H1 量到运行时传输调用。如果运行时缓冲，排队到真正送出仍在该时段之外。 [Uvicorn 0.34.0 httptools 源码](https://github.com/encode/uvicorn/blob/0.34.0/uvicorn/protocols/http/httptools_impl.py) · [asyncio transport API](https://docs.python.org/3/library/asyncio-protocol.html#asyncio.WriteTransport.write)

两个探针都读同进程的 `time.perf_counter()`。启动及退出各用显式 `CLOCK_MONOTONIC` 双读夹住同一次 `perf_counter()` 共 32 次，输出夹窗宽度和越界次数。单请求各点以 A 为零，A 前的时间为负值。C−B 还与应用原日志时间逐条核对。探针按原请求编号与客户端、代理及应用日志对应。协议层按固定方法和路径开启，各时点附在本次请求的 ASGI scope 下。探针输出仅含固定路径、原请求编号、时间、汇总计数和正控标记。原应用和 Uvicorn 正常日志仍在临时容器以维持原路径成本，只收集既定去敏行。 [原 ASGI 点位](asgi-latency.md)

## Nginx 可读边界

现用 Nginx 日志变量提供毫秒粒度的上游时长。同一次上游尝试里，源码的建连时间戳位于第一次进入发送请求逻辑、调用发送之前。完整响应头的时间戳位于上游头处理返回成功后。日志变量给出两个相对时长，不能取到逐请求交出完整请求头的绝对时点，也不能把读完响应头的事件时钟和 Python 逐请求对齐。请求完成时的 `$msec`、`$request_time`、上游发送字节数以及连接时间均无法填补上述边界。服务器准备时用 `nginx -v` 记录冻结镜像的具体补丁版本，再核对对应源码。 [Nginx upstream 变量](https://nginx.org/en/docs/http/ngx_http_upstream_module.html#variables) · [Nginx 1.27.5 上游源码](https://github.com/nginx/nginx/blob/release-1.27.5/src/http/ngx_http_upstream.c)

同一条请求的 `upstream_header_minus_connect_minus_R_to_H1` 是代理两时长之差再扣 Uvicorn R→H1 的剩余时间。它合并了从上游发送入口到 R，以及从 H1 到 Nginx 完整响应头处理成功的时间差。代理可能在运行时的写入返回前读完响应头，两边还有毫秒分辨率差异。报告保留负数及原始耗时，余量的两端各占多久仍未知。报告两端完整分段时，Nginx 交出完整请求头→R、H1→Nginx 读完完整响应头均标为未测。

## 服务器准备

复用前轮隔离矩阵的网络、原容器用户、冻结 API/Nginx 镜像、合成库、Redis、CPU/内存配额和临时清理。只挂载探针并替换该作业自己的 API 入口。调度在本轮正在执行的完整测试结束后。保持宿主机无发布端口。启动前从两版冻结镜像以无网络单次读取核对 `app.main`、`httptools_impl.py`、实际 Uvicorn 版本和 `http=auto` 选择，并记录 Python、httptools、实际事件循环及 Nginx 版本。原两版的 app.main 指纹均为 `a02ec98f9e3ba91cf0a6797773eb9f1b6a673ddbd9be9f93a035c8cfc6307602`，本次代码基线的该文件也一致。冻结镜像的协议文件 SHA-256 以服务器实际读取值为准。按官网发布源码行重建供本地静态核对的文本指纹为 `a75ebc2175ff2b80df1d7db374e6cf7c41a361489c65f631e06a81753c9afa30`。如镜像字节有差异，须确认来源与具体差异后再运行。探针启动时校验 SHA-256、Uvicorn 0.34.0 默认选中的 httptools 分支和所用源码锚点。

隔离 API 容器创建命令沿用原矩阵的网络、标签、环境及配额，新增以下两个只读挂载，并用同一镜像执行下列入口。

```sh
--mount "type=bind,src=$uat_probe_dir/asgi-latency.py,dst=/app/asgi-latency.py,readonly"
--mount "type=bind,src=$uat_probe_dir/uvicorn-latency.py,dst=/app/uvicorn-latency.py,readonly"
--entrypoint python3 "$uat_frozen_api_image" /app/uvicorn-latency.py \
  --isolated --app-main-sha256 "$uat_app_main_sha256" --protocol-sha256 "$uat_protocol_sha256"
```

优雅停机后，先核对退出状态和 `OOMKilled=false`，再提取探针行。原矩阵的 `collect.py` 按原路径生成三层 `correlated.json`。完整容器日志继续留在一次性服务器作业中，去敏产物仅提取下列类型。

```sh
docker logs "$uat_isolated_api" 2>&1 |
  awk '/^{"kind":"portal-(asgi-timing(-summary)?|uvicorn-timing-summary)"/'
```

## 正控

每版每轮复用同一合成账号、正常账号登录、相同请求顺序和配置，两名员工分别串行读取，逐轮更换临时 API 进程。先取一轮无人工延时的基线，再各跑一轮 `--control S-A` 和 `--control D-H0`，最后用新进程关掉正控重跑。两种正控均仅为本进程第一条匹配请求在标定区间加入一次约 50 毫秒异步等待。每种正控运行汇总工具时传相同的 `--control`，首条相对前后两轮同一员工的最大值增加至少 35 毫秒，目标区间绝对值至少 47 毫秒。第二条及相邻区间与无正控轮核对，保留有偏移的原记录。此等待用来验证时间点与归因的方向。

## 两人先导

用无 `--control` 的新实例跑前轮两人先导。两人、两版、本人申请与月考勤共 8 个请求，均须返回正常合成结果并四层核对所有本人申请。月考勤沿用客户端、Nginx、应用三层对应，协议探针样本仅覆盖本人申请。探针应每版两条，严格核对停机计数、时钟夹窗、逐点顺序、原请求编号一一对应和无额外样本，另核对业务表读前与读后指纹。正式压测使用同一配置的新进程时，先导如另案归档，压测汇总命令只传同批进程实际覆盖的阶段。

## 200 人测量

沿用原先的两版交错波次与 200 人档合成场景，每版预计 800 次本人申请分页读。确保合成资料、并发波次、配额和关闭正控情况的记录齐全。探针计时均在内存缓冲后统一刷新。报告应用、协议及 Nginx 的各段分位数，并按同一批 HTTP 最慢 5% 请求计算各段中位数与 P95。另核对两版各自的响应 P95 是否小于 500 毫秒。若加入探针后与前轮的排队、限流或尾延迟有明显变化，安排同条件原 ASGI 探针与协议探针交错对照，保留两份实测再解释。静态记录和正控单列，不计入 200 人样本。

```sh
python3 "$uat_probe_dir/summarize-uvicorn.py" \
  --log a "$uat_run/api-a.protocol.jsonl" --log b "$uat_run/api-b.protocol.jsonl" \
  --stage pilot 2 "$uat_run/pilot/c1/correlated.json" \
  --stage c200 800 "$uat_run/matrix/c200/correlated.json" > "$uat_run/uvicorn-performance.json"
```

以上同时包括先导与负载，适用于每版一个无正控进程贯穿两阶段的作业。正控每次只传一个阶段。按既有作业记录保留成功或原失败、配额、读前和读后指纹、容器退出与按标签清理结果。

## 本次准备的证据

本地静态解析本次两份 Python 与 Uvicorn 0.34.0 上游源码，对实读源码锚点编译了五个注入后的方法。服务器镜像内源文件、时钟、正控、两人先导和 200 人作业由后续服务器步骤验证。
