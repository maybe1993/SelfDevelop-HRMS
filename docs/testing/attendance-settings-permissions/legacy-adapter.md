# 旧考勤测试样本的精确身份衔接

本提交只调整测试样本的衔接并补边界检查，不改生产认证，不替代真实账号和真实等待检查。本机未运行测试。P2生产修复另在 `8e1cda7`，不是通过放宽生产登录来让旧测试通过。

## 原样导入的基座

本分支原先不存在 `trusted_attendance_client.py` 和 `test_trusted_attendance_client.py`。按主任务指示只从 `7e045ba` 取这两个文件原字节，纯基座提交为 `c6e74e0`；根分支已有它们，不需重复合入该基座。三个基础夹具 `test_hs01_scope.py`、`test_request_contract.py`、`test_approval_completion.py` 未合入也未改动，原角色和业务构造不变。

原边界文件整体保持 `7e045ba` 字节，SHA-256 `4e77ab6e56f1128df1d3c42941107c2edf145556b1d97ec49ffb76b9b5ff8980`，含4个测试函数、参数化后原5项。函数及断言未改，新增检查放在另一个文件，不拿新通过替代原边界。

## 仅新增九类目标

原五条P1路径保留。P2只增加以下HTTP方法及完整路径，动态ID必须是无前导零的ASCII正整数；没有为所有考勤设置或任意写入开通模拟身份。

| 方法 | 路径 |
| --- | --- |
| POST | `/api/v1/attendance/shifts` |
| PUT、DELETE | `/api/v1/attendance/shifts/{id}` |
| POST | `/api/v1/attendance/shifts/{id}/enable` |
| PUT | `/api/v1/attendance/settings/calendars/{id}` |
| PUT | `/api/v1/attendance/settings/makeup-rules/{id}` |
| PUT | `/api/v1/attendance/settings/periods/{id}` |
| POST | `/api/v1/attendance/settings/periods/{id}/lock` |
| POST | `/api/v1/attendance/settings/periods/{id}/unlock` |

仍须同时满足：此旧客户端明确登记了当前身份函数；该客户端单独生成的请求标记仍处于有效期；标记绑定的HTTP方法和完整路径完全相同。请求结束或失败就清理标记，不能把一个请求的标记挪到另一个新/旧入口。新增设置模块的衔接只在这些条件下生效。

另外明确排除任何含 `session_id` Cookie的请求，包括空值。即使碰巧存在旧样本标记，也委托核心认证；未标记、未知身份覆盖、错误方法、错误完整路径、过期标记均同样委托核心原函数。没有生产 `session_version=None` 放行逻辑。

## 新增26项边界准备

`apps/api/tests/test_trusted_attendance_p2_client.py` 只检查测试衔接的边界：九类合法路径各检查私有活跃请求能继续，而无标记/错方法/后缀路径/已结束标记不能继续；十二种非法方法或ID/路径不生成标记；未知身份不能接替；旧P1与新P2标记不能互换；含有或空 `session_id` Cookie都确实调用核心认证。

Cookie两项使用单元测试的调用记录函数检查“是否委托核心”，不用假Cookie访问真实Redis；它们不是实际登录、业务保存或服务器安全验收。原P2真实26项及P1真实21项不修改、不安装此旧样本适配，也不模拟认证。

建议服务器先运行原5项和新26项：

```text
python -m pytest /app/tests/test_trusted_attendance_client.py /app/tests/test_trusted_attendance_p2_client.py -q -p no:cacheprovider
```

再按根分支已明确登记的三个基础夹具，在新候选执行P2真实26项、P1真实21项、actor真实4项，以及班次/周周期预警、设置范围、考勤能力等业务回归。不要把31项适配边界检查当成实际业务通过。

## P1原代码保留的静态证据

`static-p1-preservation.json` 记录与 `d50fc69` 的源文件/函数比较：`attendance_schedule.py` 整文件相同，排班新增/循环/清空、月报刷新及原helper不变；`scheduling.py` 的 `recalculate` 和 `_recheck_recalculation_access` AST不变。这是本机静态源比较，不是运行测试或验收。P2仅修改已实证目标，其他函数没有顺手改写。

当前新增边界为 `PREPARED_NOT_RUN`，生产修复为 `PENDING_SERVER_VERIFICATION`。同一来源在服务器完成相关检查前，不声称全部权限或模块验收完成。
