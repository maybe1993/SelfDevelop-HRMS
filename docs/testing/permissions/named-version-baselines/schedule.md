# 排班限制与预警具名版本的真实等待准备

本批接在公出豁免组 `31a8964be99ccc98036c73ac8fb7c7c53b2ae064` 之后，只增加第二组测试及说明，第一组、共用准备、旧测试和应用均保持原样。没有在本地或服务器运行。

`test_schedule_named_versions_waiting_access.py` 覆盖 10 个入口，每个各有正常、实际等待中收回功能两项，共 20 项准备：

| 场景 | 保存入口 | 启用入口 |
| --- | --- | --- |
| 日历工作班限制 | `POST /api/v1/attendance/settings/calendar-restriction-versions` | `POST /api/v1/attendance/settings/calendar-restriction-versions/{version_id}/action` |
| 排班修改期限 | `POST /api/v1/attendance/settings/edit-window-versions` | `POST /api/v1/attendance/settings/edit-window-versions/{version_id}/action` |
| 相邻排班重叠限制 | `POST /api/v1/attendance/settings/overlap-versions` | `POST /api/v1/attendance/settings/overlap-versions/{version_id}/action` |
| 每周排班工时预警 | `POST /api/v1/attendance/settings/weekly-warning-versions` | `POST /api/v1/attendance/settings/weekly-warning-versions/{version_id}/action` |
| 考勤周期排班工时预警 | `POST /api/v1/attendance/settings/period-warning-versions` | `POST /api/v1/attendance/settings/period-warning-versions/{version_id}/action` |

首批动作明确为 `enabled`，不把它计作停止、重复启用或来源变化的覆盖。

## 真实业务准备

复用 `named_version_writer` 的真实 Cookie、独立部门、正常新入职员工、正常排班与打卡，以及原工资、非空个税和另一位已锁定员工的手工考勤保护样本。正常入职先为试用期，本组通过正常转正接口变为在职，再通过正常接口补齐整个 2026 年 11 月的排班，不直接改状态、不修改既有班次时间或其他员工排班。

每项通过正常接口单独创建原合规规则，再用当前接口读取摘要，指定员工与日期另存版本。五种来源分别为：

- 日历限制：正常新增周末休息日历，勾选休息日、节假日禁止排工作班；先通过正常预览核对一个工作日，再保存与启用，避免在正常对照中人为制造排班冲突。
- 修改期限：明确使用“本月及以后”的设置，并保存明确日期范围。该样本只检查版本保存权限，不执行过期排班修改，不伪造服务器日期。
- 相邻重叠：明确启用相邻排班检查；现有合成班均为正常八小时日班，首尾不重叠。
- 每周预警：明确阈值 48 小时，范围为周一至周日的完整一周。预警允许保存，不把超时预警当作强制禁止。
- 周期预警：正常新增只适用于本批独立部门的考勤周期，1 日至月末，读取周期摘要，明确保存 11 月 1 日至 30 日完整周期，阈值 240 小时。不修改原周期范围；如隔离库另有同时适用的非默认周期，保留正常核对失败和原因，不裁掉旧周期或放宽判断。

日期、人员、日历、周期和规则摘要全部来自真实接口及实际模型；没有模拟 Principal、私有身份标记或可信审批造数。所有准备先于等待和状态快照完成。

## 实际等待和保存结果

十个入口都在当前业务链里调用考勤输入事务闸。共用观察按 holder PID 验证请求确被独立连接阻塞，并确认同一 advisory 锁的持有、等待和对应 SQL；正常完成撤权后，再确认原请求仍在相同等待位置，之后释放闸门。

这 20 项只属于普通业务事务等待，不是数据库维护事务占表或 INSERT 等待；不和先前两项维护表样本混计，也不用客户端暂停代替。

正常用例核对新版本或新事件的来源、人员、日期、经办及具体参数，并逐字段确认除此之外所有旧行保持。撤权要求返回 401，所有业务记录保持；日志仅打印 `SCHEDULE_NAMED_VERSION_WAIT`、动作、等待分类、状态、变化表名和保持性布尔值。

清理只涉及本批名称和来源：先删本批版本事件及版本，再清本批合规、周期和日历，随后由共用夹具清本批新员工及导入资料。工资、税费和另一位员工的旧手工结果不改写。

## 当前状态

本组 20 项、公出豁免组 20 项均只完成静态准备，实际结果为 `unknown`，等待主负责人统一安排服务器。先保存基线真实结果，再按实际失败修复；准备错误、业务规则拒绝和权限问题分别核对，不预报通过或漏洞。

这两组是 20 个独立入口的保存和首次启用权限样本，不等于具名版本全业务验收、完整角色体系、最终同版测试或 Safari 已完成。原 47 项及 `H2-04 PARTIAL` 保持。静态指纹与旧文件保持情况见 `schedule-static-preparation-20261201.json`。
