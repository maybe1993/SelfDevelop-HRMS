# 员工申请和月考勤读取计时工具

使用已有的隔离 API、PostgreSQL、Redis 和合成账号。客户端只发出员工申请分页和本人月考勤的 GET 请求。它按员工、代理分别先建 HTTP/1.1 连接，把建连和批次发出后的耗时分开记录。每个员工同一时间最多有一条读取请求，批次内的响应全部到达后才核对内容。读取超时、连接中断、非 200 和读取内容异常原样计入回执，工具不会重试已发出的请求。

## 准备两版隔离代理

用当前受测版本的 `infra/nginx/hrms.conf` 生成新配置。如果两版隔离代理各自所在网络的 API 名称都是 `api`，可挂载同一生成文件。若代理与两版 API 共用一个网络，在起始配置里明确各自的隔离上游名称，再分别生成配置。按已有隔离作业方式在服务器挂载到 Nginx 的 `/etc/nginx/conf.d/app.conf`，用隔离容器里的 `nginx -t` 核验，再由主代理安排启动这两个隔离入口。已有日常入口继续照常提供服务。

```sh
python3 "$probe_dir/collect.py" nginx "$probe_base_nginx" "$probe_private_dir/nginx-timing.conf"
```

生成配置保留应用收到的 `X-Request-ID`，另外用 `X-HRMS-Measurement-ID` 返回 Nginx 生成的同一个编号，即使代理报错时也可关联。新增访问记录只包含这两个 GET 路由的路径、状态、请求编号和时间。应用照常输出原有的 `hrms.api` 中间件日志。无需在应用里添加跟踪钩子。读取端使用项目 API 镜像内现有的 Python 3.12 和 `h11`。

## 准备合成账号与预期结果

在权限为 0700 的临时目录准备场景文件，权限设为 0600。按已有隔离作业用合成账号正常登录，分别取两版会话的 `session_id` 值。如果两版明确共用同一 Redis 和会话配置，可复用同一员工的 Cookie。预期结果从合成资料和独立 SQL 读回取得，填入实际申请编号、标题、业务类型、状态、总数、日报日期和出勤分钟。申请项按编号降序填第一页，最多 20 项。日报按日期升序填当月全部记录。两人应有可区分的申请编号及日报数据。

下方是格式示例。准备低并发校验时，用同样结构补全第二个合成员工，将示例值换成隔离环境的真实合成结果。对照版本使用相同的业务资料，提交编号和时间也应一致。Cookie 保存在私有场景文件里，响应正文和校验用摘要只存在进程内存。输出只包含员工序号、校验结果、请求编号及耗时。

```json
{
  "period": "2026-11",
  "origins": {"a": "http://proxy-a", "b": "http://proxy-b"},
  "subjects": [
    {
      "cookies": {"a": "SyntheticLoginCookieA", "b": "SyntheticLoginCookieB"},
      "requests": {
        "total": 1,
        "items": [
          {"instance_id": 41, "title": "合成甲外出", "business_type": "outing", "status": "approved"}
        ]
      },
      "attendance": [{"work_date": "2026-11-03", "actual_minutes": 360}]
    }
  ]
}
```

## 服务器低并发校验

在独立网络的普通客户端容器内运行下面的命令，将标准输出保存到私有目录。用两名合成员工，每次只放行一人，按 A、B 顺序各读两个端点。预期产生一条测量计划与 8 条读取记录。客户端中断或漏测时，合并会保留已读结果并标为 `NEEDS_REVIEW`。第一次实测先用这一配置，由主代理另外安排并发测量时段。

```sh
python3 "$probe_dir/drive.py" "$probe_private_dir/scenario.private.json" \
  --order a,b --concurrency 1 > "$probe_private_dir/client.jsonl"
```

记录实际启动时间。读取结束后，在服务器将两版 Nginx 和应用容器的 `docker logs --since` 输出分别收进同一私有目录，然后合并。下面的命令假设已按示例文件名保存日志。

```sh
python3 "$probe_dir/collect.py" join --client "$probe_private_dir/client.jsonl" \
  --nginx "$probe_private_dir/nginx-a.log" "$probe_private_dir/nginx-b.log" \
  --app "$probe_private_dir/api-a.log" "$probe_private_dir/api-b.log" \
  > "$probe_private_dir/correlated.json"
```

验收这 8 条记录要逐项核对。

- 每条均返回 200、命中本人预期数据，并与该员工首次有效读取的完整 JSON 内容一致。对照用 JSON 字段与数组值判断一致，允许 JSON 对象键的输出顺序变化。
- 客户端、Nginx 和应用的请求编号一一对应，路径和状态相符，合并结果为 `PASS`。如果有缺失或重复，请保留原回执。代理重试会留下原始上游时间序列，汇总只对单次上游请求的时间计入 P95。
- 每条记录包含 `client_http_ms`、`nginx_request_ms`、`upstream_connect_ms`、`upstream_headers_ms`、`upstream_response_ms` 和 `app_ms`。`client_connect_ms` 只在新建套接字时出现。复用同一连接的后续请求应为空，复用后端连接的上游建连时间可以为 0。
- 批次计时从放行开始。比较 `client_send_delay_ms`、`client_http_ms` 和 `client_wave_ms`，检查放行到实际发出之间的排队。后续对照同时记录驱动、两版 API、数据库、代理和宿主机的 CPU 统计。分段时间覆盖的边界不同，只有按同一请求编号对齐之后才比较，汇总 P95 只在同一并发量和同一端点内对照。
- 可在同一隔离代理另发两条无 Cookie 的正常 GET，确认两个入口都返回 401。另用只换两个合成员工测试 Cookie 的临时场景文件跑一次同样的低并发命令，确认仍是正常 HTTP 200 且业务校验失败。之后删去含 Cookie 的文件，保留去敏汇总和校验范围。

参与对照的连接为测试客户端到 Nginx 的持久连接。连接可能在轮次之间正常关闭，下一批会在放行前重新建立，再单独记录建连时间。正式性能测量时用同一资料和相同资源预算交错两个版本，默认批次之间等候 100ms。分批读取和一次放行 200 人分别跑、分别报告。低并发校验确认测量链路和内容，U9 的 P95 达标与 U8 浏览器首屏另行验证。

## 服务器并发复测

选择无其他压测或构建争用的四核时段。用同一份 200 人合成资料与隔离代理，对照版固定为 `50ce0d5f`，候选记录实际构建提交和镜像。两版保持数据库、Redis、代理配置、会话条件和资源上限一致。登录和低并发校验完成后，逐个并发量交错读取申请分页。每个并发量的客户端回执单独保存，合并时使用覆盖该作业的独立代理和应用日志。

```sh
for concurrency in 1 20 50 100 200; do
  python3 "$probe_dir/drive.py" "$probe_private_dir/scenario.private.json" \
    --route requests --order a,b,b,a,b,a,a,b --concurrency "$concurrency" \
    > "$probe_private_dir/client-$concurrency.jsonl"
done
```

保存各轮业务核对结果、成功数和错误、HTTP P95、发送排队、代理各阶段和应用计时。用同请求编号对齐，记录客户端和各容器的 CPU 限流与宿主机负载。若客户端限流或主机争用仍影响测量，保留该轮并在下一空闲时段补测。按并发量和版本报告 P95。200 人分批读取和 200 人同时放行分别给出结果。浏览器首屏由主代理统一安排 Safari 实测。
