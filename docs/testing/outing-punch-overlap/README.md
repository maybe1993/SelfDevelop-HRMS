# 外出与打卡重叠只读核对证据

实施记录见[本轮记录](../../operations/outing-punch-overlap-preview-2026-11-23.md)。最终通过状态以`verification.json`为准；没有该文件或尚未通过时，不能据本目录宣称已验收。

这里仅归档测试摘要、源码哈希、去敏浏览器结论和原始证据哈希。服务器保留受限的完整测试日志、隔离快照、正式备份及回退资料。Safari原始文本和截图只留本机忽略目录，口令、账号快照、数据库备份、业务明细均不进入GitHub。

`source-test-closeout.json`固定实际受测的运行和测试文件。`gate.json`核对完整测试、发布镜像、五个只读阶段及浏览器隔离结果；`verification.json`再核对部署后双账号Safari、原39表及账号一致、控制表零计数和临时资源清理。最终提交与受测代码相同的封存另存服务器`final-verified.json`，避免在提交中自引用自己的哈希。

设计前的现状与算术例子保留在相邻`outing-punch-overlap-design`目录，属于历史设计证据，不能替代本次实现测试。
