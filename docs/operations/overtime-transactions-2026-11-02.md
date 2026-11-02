# 加班并发与失败回滚专项（2026-11-02）

本轮只增加服务器测试和核对证据，不改业务算法、页面、迁移或正式资料。正式仍运行 `ots-2e51a6e-20261102-r1`，迁移 `0026_overtime_source`。本轮事务专项为 PASS / LIMITED-SCOPE；H2-02整体仍为PARTIAL。

## 检查范围

新增5项测试使用真实账号登录，两个HTTP客户端各自建立数据库事务。批准和取消均先让第一事务写入但暂不提交，再启动第二请求，用PostgreSQL的 `pg_blocking_pids` 直接确认不同数据库连接之间发生锁等待。只有观察到等待才放行第一事务，没有用“两次请求都成功”来代替并发证据。

批准并发应只有一条专项、一份来源凭据、一条影响记录和一次审批动作；第二请求因待办已处理返回404。取消并发两次均可返回200，其中一次标记为重复处理，保留第一次原因；原审批仍为approved，专项变为cancelled，影响记录总数为2。

失败验证在三处主动抛出 `IntegrityError`：批准的专项已经flush但其余来源资料尚未全部flush、批准相关业务资料全部flush后、取消及其变化资料flush后。每次都通过新数据库会话核对回滚，再实际重试并核对只生效一次。故障只注入pytest的独立进程，正式服务和Safari演示服务都不注入异常。这是事务回滚证据，不等于断电、磁盘耗尽、网络故障或数据库高可用演练。

## 完整检查与Safari实际操作

正式完整API镜像在独立空库完成迁移，开发、生产两种模式各 **1120 passed**（243.00秒、236.47秒），退出码0，健康、数据库/Redis连接及21.75检查均通过。测试仅挂载测试目录，应用和迁移均来自镜像，没有挂载本地应用覆盖它。[完整日志](../testing/overtime-transactions/backend-tests.txt)、[完整检查记录](../testing/overtime-transactions/api-tests.json)

运行页面未改，本轮未重新构建、部署或重跑前端测试；上一轮110项是历史结果，不计为本轮新验证。

完整检查通过后，本地Safari在独立合成环境中实际执行：E002提交11月3日18:00–20:00、2小时的申请；admin确认批准、打开来源、填写“演示取消，不再安排”并再次确认取消；E002重新登录后查看本人取消结果与原因。使用指定管理员审批，没有直属上级场景。每次写入后均回读，提交后pending且无业务记录，批准后专项/凭据/影响各1条，取消后原审批approved、业务cancelled、专项与凭据仍各1条、影响2条。

正式Safari原员工登录过期，重新登录E002及admin后分别只读打开加班列表；没有正式业务提交、批准、取消或重算。Safari截图实际2880×1600，沿用现有窗口，缩放比例未独立测量。原始截图和状态保存在本地已忽略目录，不提交正式人员画面和其他标签页。并发、失败注入由服务器真实事务测试覆盖，不称Safari逐项已做。[浏览器摘要](../testing/overtime-transactions/browser-summary.json)、[提交回读](../testing/overtime-transactions/browser-submitted.json)、[批准回读](../testing/overtime-transactions/browser-approved.json)、[取消回读](../testing/overtime-transactions/browser-cancelled.json)

## 正式资料与清理

正式36张表（原33张及规则版本、加班执行事件、加班来源凭据）全部字段前后相同，不删除字段、不按NULL对齐。仅保存行数和全部字段摘要，不提交正式原始业务内容。正式加班凭据0条，影响记录中的加班关联仍全部为空；历史没有补写。本比较不包括登录日志和账号最后登录时间等正常登录记录。[36表比对](../testing/overtime-transactions/formal-business-final.json)、[新增内容核对](../testing/overtime-transactions/formal-extra.json)、[比对脚本](../testing/overtime-transactions/business-snapshot.py)

演示5个容器、2个网络及本轮测试目录已清理，测试临时资源无残留；本轮SSH回环转发和随机演示口令临时文件已清理。正式readyz正常，同宿主机nginx和new-api容器正常。[清理记录](../testing/overtime-transactions/cleanup.txt)

服务器验证记录保存在 `/opt/hrms-verification-records/otp-dd76515-20261102-r1`；这是验证归档，没有切换正式版本，也没有执行新迁移。

## 已保存的专项证据

开发、生产模式各5项通过，退出码0。[原始输出](../testing/overtime-transactions/special-tests.txt)、[检查记录](../testing/overtime-transactions/special-tests.json)、[结构化证据](../testing/overtime-transactions/transaction-proof.json)

| 模式 | 批准持锁/等待连接 | 批准等待类型 | 取消持锁/等待连接 | 取消等待类型 |
| --- | --- | --- | --- | --- |
| development | 90 / 92 | transactionid | 108 / 110 | advisory |
| production | 173 / 175 | transactionid | 191 / 193 | advisory |

批准失败后，审批仍待处理，没有新增动作、专项或凭据；取消失败后，原批准记录和来源保持原值，没有残留取消信息。三类失败都完成重试。日志中的3类预期异常来自主动注入；没有把这些异常删去，也不将它们解释为正式服务报错。预验两模式各5项通过后，仅补强了测试失败时释放等待任务的清理逻辑，断言未放宽；最终专项与完整套件使用补强后的同一测试文件。

本地228份运行相关文件与上一轮清单逐项一致，服务器测试副本的228份文件及50份测试文件也逐项一致；API镜像中的110份应用/迁移文件重新核对通过。正式、隔离演示和测试所用API完整镜像为 `sha256:949a736ec00442cecd86433fa0ae4b674ee9e8ba498f95a49411e6171c2e6dfa`，Web为 `sha256:f58ebe613ac44d8f214b01cc4fe76f359cb24d4a476352ebf8bb57062abf7705`。[源码检查](../testing/overtime-transactions/source-check.json)、[API镜像检查](../testing/overtime-transactions/api-audit.json)、[运行核对](../testing/overtime-transactions/runtime.json)

## 后续范围

本轮不使审批区间自动参与有效加班计算，不新增加班费或调休。H2-02整体仍为PARTIAL。下一实施单元应先核对审批区间与打卡、排班工作段的交集口径及版本引用，再接入计算；跨日归属、额外休息、补偿和自定义倍率不能默认为已支持。既有Safari工资锁定NOT VERIFIED保持。
