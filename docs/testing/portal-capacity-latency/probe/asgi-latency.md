# 本人申请分页的隔离 ASGI 测量

入口 `asgi-latency.py` 只用于无宿主机端口的服务器临时作业。同一镜像的原应用入口保持。它先核对冻结的 `app.main` 文件 SHA-256，再查找 `request_context` 成功路径上两个精确的计时语句。脚本在进程内替换读时钟的调用，现有计时的秒数差、乘数、四舍五入及日志保持。异常路径仍执行原逻辑，探针另计缺项。启动前校验值或语句不匹配时退出。

仅记录 `GET /api/v1/my/requests/page`。每条包含原请求编号、固定路径及相对同一单调时钟 A 点的毫秒数。编号取应用赋值后的 `request.state.request_id`。除此之外只读 ASGI 消息类型及 `more_body` 标志。请求、响应头、Cookie、查询参数、正文和账号均不进入探针记录。Nginx 记录的完整上游响应头耗时可以按编号与它核对。

| 点位 | 实际边界 |
| --- | --- |
| A | 最外层探针收到该请求的 ASGI 调用 |
| B | 原 `request_context` 开始计时读取的时间 |
| C | 原 `request_context` 成功路径结束计时读取的时间 |
| D | 最外层开始把 `http.response.start` 交给下游服务器 |
| E | 对应的 `await send` 返回 |
| F | 最终 `http.response.body` 的 `await send` 返回 |

D、E 和 F 记录应用进程调用边界。Nginx 实际读到完整响应头的边界另行记录。正常请求期间只在单进程内缓冲，优雅停机后输出 `portal-asgi-timing` 和 `portal-asgi-timing-summary` JSON 行。每个 API 进程最多存 10000 条，汇总记录总数、溢出、缺点和缺编号。结果完整性须同时核对各隔离实例汇总与探针原始请求总数。

## 准备服务器命令

沿用一次性隔离项目的镜像、合成数据库、Redis、Nginx 测量配置、低优先级限额及临时清理。使用只读挂载和原容器用户，用下列命令创建本次隔离 API 容器。对照和候选都要先核对完整 revision、镜像 ID 和来源清单。下列 SHA-256 是 `50ce0d5f` 与 `a055a582` 两版 `apps/api/app/main.py` 的源码指纹，两版的该文件相同。

```sh
docker create --pull=never --name "$uat_api_name" \
  --network "$uat_internal_network" --network-alias "$uat_api_alias" \
  --label "io.hrms.uat02=$uat_job_id" --cpus 1.50 --cpu-shares 64 --memory 768m \
  --env-file "$uat_isolated_api_env" \
  --mount "type=bind,src=$uat_probe_dir/asgi-latency.py,dst=/app/asgi-latency.py,readonly" \
  --entrypoint python3 "$uat_frozen_api_image" /app/asgi-latency.py \
  --isolated --app-main-sha256 a02ec98f9e3ba91cf0a6797773eb9f1b6a673ddbd9be9f93a035c8cfc6307602
```

正式性能采样省略 `--control`。先用同环境两名合成员工串行测一轮无延时请求，再分别重启探针实例执行 `--control A-B`、`--control B-C`、`--control C-D` 三轮。每个进程只在第一条合格 GET 的指定区间注入一次约 50ms 异步等待，后续读取保持。对照第一轮核对三次延时各自落入指定区间，Nginx、应用和探针编号可对应。退出汇总应为 `control_used: true`、无溢出且无缺项。正式性能测量须新建无正控选项的实例，归档 `control: null` 和 `control_used: false`。

测量完成后沿用原任务的优雅停机和按标签清理方式，先让 Uvicorn 退出并输出缓冲，再收集指定的测量 JSON 行。异常结束且缺少汇总时保留原状态，该次结果需要核对。两人标定已在服务器复验，20 人和 200 人尚未启用此探针。见上一级的两份去敏回执。

## 两人服务器回执

2026 年 12 月 4 日在候选 `a055a582` 的冻结镜像完成。四种探针配置均通过静态检查。R1 的 8 次本人读取内容与编号关联通过，C→D 约 50ms 正控实际为 48.950ms，低于首轮验证器设置的 49.5ms 绝对下限。R1 因此退出 1，未到关闭延时的复核，临时资源清理通过。[R1 失败回执](../a055a582-asgi-two-person-r1.json)

R2 沿用同一探针字节和候选镜像。只将验证器的绝对下限改为 47ms，保持同一员工相对两轮无延时检查至少增加 35ms。五轮共 10 次 HTTP 200，合成内容及客户端、Nginx、应用和探针请求编号逐条一致，A–F 顺序完整，C−B 与原应用计时一致。相对无延时两轮的最大值，A→B、B→C、C→D 分别增加 50.191、49.735、50.257ms。关闭延时复核通过，零缺项、零溢出，合成资料保持，日常站前后均健康，临时资源清理通过。[R2 通过回执](../a055a582-asgi-two-person-r2.json)

## 四核性能复验

与工资专项和整套检查错开后，按四核矩阵的镜像及配额准备一次性内网环境。正式采样使用无 `--control` 的探针实例，在同一环境先做两人读回和请求编号对齐，再执行已批准的交错波次。报告各版的 HTTP P95 及 A–F 分段，用同一请求编号核对 Nginx 完整上游响应头计时，并保留 CPU、限流、资料回读和清理。把探针正控和 20 人、200 人的业务性能分开记录。[原四核矩阵和量化范围](../a055a582-matrix-r1.md)
