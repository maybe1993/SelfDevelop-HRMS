# 花名册与合同原件版本的完整检查

12 月 3 日在独立服务器检查应用版本 `5a0e40cb`。后台两种设置分别收集 290 份文件、4,185 项。网页沿用同一测试版本先完成的 3 份文件、17 项，再检查其余 116 份文件。两组作业都使用演示环境。[启动回执](server-checkpoint.json)

后台沿用该版原应用，另行加载两份修正的测试资料。历史参保检查改用现有的旧单样例，加班检查使用实际班次，分别判断工作日、休息日和节假日。两项修正所在的分支提交为 `f9c9577d`。网页已修正检查结束后保存结果的步骤。

## 0083 自身后台完整检查

开发设置共通过 4,179 项，6 项未通过，原状态 `NEEDS_REVIEW`。第 10 批的一项是发布流程与账号维护互相等待。第 13 批的五项是测试原先指定申请人批准自己的补卡，系统按现行规则拒绝。[开发设置结果](server/hrms-dec03-full-api-r1/development-summary.json) · [第 10 批原结果](server/hrms-dec03-full-api-r1/development-10.json) · [第 13 批原结果](server/hrms-dec03-full-api-r1/development-13.json)

原后台作业在 12 月 3 日 21:11（北京时间）记录终态 `NEEDS_REVIEW`，退出码 `143`，954 份来源复核完成。生产设置共收集 4,185 项，前 9 个完整批次共通过 1,510 项，第 10 批只有日志，应用探针未完成。[后台原始终态](server/hrms-dec03-full-api-r1/result.json) · [生产设置收集回执](server/hrms-dec03-full-api-r1/production-plan.json) · [首个已完成批次](server/hrms-dec03-full-api-r1/production-01.json) · [最后一个已完成批次](server/hrms-dec03-full-api-r1/production-09.json)

工时候选起点 `bb4f1282` 已包含流程发布修正 `a0727fcb`，后台两种设置针对原失败各通过 1 项，相关用例各通过 31 项。补卡测试改用另一位审批人账号办理。在 0083 应用上，补卡文件两种设置各通过 13 项。该测试修正已补入独立整合分支。[流程发布复验](../flow-publish-order/README.md) · [补卡复验](../makeup-independent-reviewer/README.md)

## 0083 自身网页完整检查

119 份文件、1,023 项通过，原作业退出码为 0。服务器在检查前后核对 954 份来源，五份网页产物一致。[完整网页结果](server/hrms-dec03-full-web-r1/web-full-verification.json) · [退出码](server/hrms-dec03-full-web-r1/web-full-remaining.exit)

## 已保存的打卡回执与调班抄送

补充两项普通角色检查。打卡回执按原上传人和当前负责部门读取，另行核对原打卡和导入批次。调班抄送按实际收件人、流程步骤字段、角色字段许可和当前负责部门显示，另行确认原排班和待办状态。补卡双账号用例一并在工时候选对应的后台镜像复验。[检查源码](../../../apps/api/tests/test_attendance_role_readback.py)

首次检查在新测试文件的只读挂载阶段退出，业务检查未开始。复验改用测试目录副本，应用及两份测试文件沿用首轮来源。后台镜像对应 `13202f2a`，运行代码与整合分支逐文件一致。两种服务器设置各通过 15 项，其中打卡回执 1 项、调班抄送 1 项、补卡 13 项。回读确认保留原打卡和导入批次，调班仍在待批。服务器在运行前后核对 363 份应用来源与 317 份测试，健康检查、薪资折算基准和临时资源清理通过。[首轮结果](server/hrms-dec03-role-readback-r1/result.json) · [复验结果](server/hrms-dec03-role-readback-r2/result.json) · [环境检查](server/hrms-dec03-role-readback-r2/probes.json)

## 已结束的旧版检查

| 版本 | 服务器实际结果 |
| --- | --- |
| 0075 后台 | 两种设置均运行 265 份文件、3,898 项，各有 3,894 项通过。每种设置未通过的都是三种加班场景和一项角色设置。修正对应的检查资料后，在原应用上分别复验，两种设置下这四项均通过。原完整结果为 `NEEDS_REVIEW`。[分项复验说明](https://github.com/maybe1993/SelfDevelop-HRMS/blob/d390abdc/docs/testing/permissions/role-replay-0586bfa8/README.md) |
| `b1140e4f`、`509fb45d` 后台 | 两个完整作业均在收集用例时退出。旧参保单检查引用了一个已更名的测试方法，两组均未开始业务检查。 |
| `b1140e4f` 网页 | 后续 112 份文件有 110 份通过，984 项通过，2 项超时。分别是代录请假的证明查看权限、代录名单加载失败后的重试。后续 509fb45d 版中，这两份相同的检查文件分别有 6 项、7 项通过。 |
| `509fb45d` 网页 | 同一测试版本先完成 5 份、17 项，再完成 112 份、994 项。逐项核对后，合计 117 份、1,011 项，覆盖无重复，未记录未处理的网页错误。原程序在写入退出值时出错。此次已从原输出核对每份文件的通过数、实际执行名单和 945 份来源，原进程退出值仍缺失。 |

## 已完成的普通角色检查

在花名册和合同原件所在的服务器应用版本上，授权 HR 办理到期调动后，员工进入新部门。另一份未来生效的调动由 HR 填写原因取消，员工仍在原部门。员工另用本人账号查看已转入的 60 分钟调休，两个请假入口都显示 1 小时。两种设置分别通过 3 项，演示资料已清理。[三项角色结果](personnel-leave-roles.json)

## 角色检查和后续顺序

先核对当前合并版本完整测试中的失败，再检查本地 Safari 上的员工、授权 HR 和受限 HR 是否分别看到正确的花名册与合同原件。各版累计清点了 344 个业务入口。每个入口的实际角色、操作和对应版本均已单独登记。正式发布和公司业务验收另行记录。[角色和业务记录](https://github.com/maybe1993/SelfDevelop-HRMS/blob/d390abdc/docs/testing/permissions/normal-business-role-results.md)

服务器两项任务在 `/opt/hrms-release-backups/hrms-dec03-full-api-r1` 和 `/opt/hrms-release-backups/hrms-dec03-full-web-r1` 留存结果。后台终态及已完成的生产批次回执已归档，原日志保留在服务器。启动资料仍见 `launch.json` 和 `started.json`。
