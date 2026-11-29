# 计件接入检查记录

本批已发布，使用说明及限制见[交付说明](../../operations/piecework-payroll-2026-11-29.md)。正式0050；正式源码标签指向143f1dc。后续0051角色显示候选不在本批正式版本中。

| 入口 | 证明范围 |
|---|---|
| [最终汇总](r9/release-verification.json) | 本批发布、组件、完整检查、资料保护及清理；不是全项目验收。 |
| [后台完整](r5/api-full.json)、[实际终态数量](r5/full-status-summary.json) | 同一R5后台，两配置各2191；R9没有重新跑一份相同后台完整检查。 |
| [来源对应](r9/api-component-source-match.json) | 最终网页源码中的344份后台、基础及检查输入与受测R5一致。 |
| [最终网页完整](r9/web-tests.json) | 65文件633项，专项32项，五份受测与发布文件一致。 |
| [正式保护](r9/formal-preservation-after-safari.json)、[正式Safari](r9/native-formal-readonly.json) | 原字段保留、浏览阶段106类一致、双账号重新登录只读和100%显示。 |
| [正式恢复](r9/formal-post-release-restore.json)、[合成恢复](r9/synthetic-final-restore.json) | 正式106表662行、合成106表567行恢复核对；不代表全主机恢复或公司恢复时限验收。 |
| [合成原记录](r5/original-records-verification.json) | 明确剔除本轮新增资料和已记录的角色、会话、当月税额变化后，原96类原字段保持。 |
| [清理](r9/cleanup-verification.json) | 六个合成服务、两个网络及临时配置已备份后清理，正式及其他应用健康。 |

原失败、检查准备错误及各版本分别保留。较早网页R5/R6/R7完整各631/632/632，只属于各自版本；R8新检查准备不完整，31通过1失败。角色显示的两个反例属于后续未完成事项，不在本批写成已修复。

原生截图和文本只在本机项目`tmp`，原数据库备份、配置及日志只在服务器受保护目录；Git保存去敏报告和文件指纹。测试金额均为合成工资，站内发放工资条不涉及银行转账。
