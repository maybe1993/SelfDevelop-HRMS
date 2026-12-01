# 归属方案、考勤锁定及节假日保存权限修复

状态：`CANDIDATE`，生产修改已提交，尚待统一服务器验证。本地仅编辑和静态检查，没有运行应用、测试或服务器作业。

生产提交：`f0b46dea373960f2d4db53e17512b6b57bdc0bc9`。基座：`8433d1dd4c02d346d8101033f32e911b18487494`。

## 已知原结果与修复范围

按主负责人提供的服务器原记录，未改的 API627 镜像中，考勤业务闸等待这组6项正常对照通过，18项等待中撤权、缩范围或停用失败；另一个维护事务占表场景1项正常通过、1项撤权失败，没有准备错误。原应用及原失败保留，不能用本候选的静态检查宣布已经修好。日志指纹和公开逐项说明由主负责人按原件另存，不在这里猜填。

仅修改已实证的五个函数，覆盖六个动作：

| 函数 | 保存时增加的检查 |
| --- | --- |
| `day_policies.save` | 保存归属方案的实际写入完成后，重新确认当前登录和全公司考勤维护范围 |
| `day_policies.action` | 启用、停止或重复动作完成后重新确认；原来另需的 `attendance:calculate` 仍保留 |
| `attendance_locks.create` | 锁定记录、事件及可能的缺卡核定都完成后重新确认，再统一提交 |
| `attendance_locks.unlock` | 解锁及重开处理的实际写入完成后重新确认；“已经解锁”的提前返回也检查 |
| `attendance_schedule.upsert_holidays` | 每条节假日写入都完成后重新确认；沿用原 `attendance:write` 规则，不新增全公司范围限制 |

前四项复用既有 `rule_versions._recheck_manager_write`，节假日复用既有 `_recheck_schedule_access(..., [])`。共用函数均未修改：先完成实际 SQL 的 `flush`，再核对当前登录、刷新经办的员工档案及重建管理范围。没有生产测试标记识别，也没有 `session_version is None` 放行。

归属算法、版本摘要、启停依据、期间锁定、缺卡核定、重开处理、冲突检查、理由及原返回内容保持。其他待检查版本入口本批不预修。

## 变更范围的静态核对

对三份生产文件逐项比较语法树：只移除新增的 `Request` 参数、对应导入和权限复核调用后，整个文件与基座完全一致。确定只有上述五个函数变化；其他顶层函数分别为归属4个、锁定3个、排班节假日33个，均原样。

| 原检查或共用文件 | SHA-256，均未修改 |
| --- | --- |
| `apps/api/tests/test_day_period_waiting_access.py` | `2162efcfaec4a07f7b1a796a8b345a4a676c2367533c4c32577b15831e022226` |
| `apps/api/tests/test_day_period_maintenance_waiting_access.py` | `abcfa64cebdc1d4b67d608f15e6f37c3e998136473f3262945d4431c8001b40e` |
| `apps/api/app/api/rule_versions.py` | `a74d0a499a50b79236b6e132ebd92a1ed25aa5b002a85c0d46fb9357394b701c` |

| 修改后的生产文件 | SHA-256 |
| --- | --- |
| `apps/api/app/api/day_policies.py` | `662e0a8e9a07e80e727781f7fd03dd226acb55be646b2805ceceeb25fa68c511` |
| `apps/api/app/api/attendance_locks.py` | `1c354bfc3dd29abb0df80c230c223af28548af5e7db20a1d8895508715c55bfd` |
| `apps/api/app/api/attendance_schedule.py` | `37a4608985b99cea8769c51fbb0edef19b4a4f75d6eb0eb1bc5400f7bc2ceaae` |

## 旧模拟检查的限定衔接

另行提交测试衔接，不混在生产修复提交中。`trusted_attendance_client.py` 只增加以下六个精确 `POST` 动作的允许范围，原分发、身份登记及标记生命周期函数完全不改：

- `/api/v1/attendance/settings/day-policies`
- `/api/v1/attendance/settings/day-policies/{正整数}/enabled`
- `/api/v1/attendance/settings/day-policies/{正整数}/stopped`
- `/api/v1/attendance/settings/period-locks`
- `/api/v1/attendance/settings/period-locks/{正整数}/unlock`
- `/api/v1/attendance/holidays`

新增独立 `test_trusted_attendance_day_period_holiday.py`，六项参数样本检查准确方法、路径、正整数编号、当前已登记身份函数及本次活跃标记。跨请求挪用、未知或失活标记、缺标记、替换/删除身份均拒绝；预览、错误方法、尾斜线、额外路径、无效编号及错误启停词不纳入适配范围。新路径和原重算路径相互检查不能挪用标记。

任何带 `session_id` 的请求均委托真正的认证函数；测试中的空值和 `synthetic` 仅核对委托边界，不是有效 Cookie，不作为真实登录或业务验收。原真实数据库账号和 Cookie 的26项检查保持独立，必须在服务器实际执行，不能被这个旧模拟衔接替代。

## 交给服务器的下一步

先统一在候选上运行原业务闸24项和维护占表2项，再运行新增六项严格边界及原归属、期间锁定、节假日、闭账核定和历史保护专项。正常保存和已解锁重复请求仍须保持原行为，失败请求的原单、锁定人员、手工考勤和旧工资税费须保留。

本说明不提供尚未执行的结果。后续同版完整检查、统一 Safari、正式发布及正式账号复验仍单独记录。
