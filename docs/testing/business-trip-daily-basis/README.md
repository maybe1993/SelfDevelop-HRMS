# 日报单列出差分钟验证资料

本目录保存去敏的镜像、测试、发布门槛及浏览器核对摘要，不包含口令、原始业务行、Safari原始页面或截图。完整过程见[实施记录](../../operations/business-trip-daily-basis-2026-11-23.md)。

`gate.json`核对最终R4完整镜像、两模式测试、实际事务等待、六阶段43类业务只读及原字段；`verification.json`进一步核对正式Safari双账号、原39表原字段与账号一致、零计数及资源清理。`source-test-closeout.json`列出受测源码哈希；`isolation-safari-local-checks.json`和`formal-safari-local-checks.json`仅保存本机浏览器结论、尺寸及文件哈希。`failures-summary.json`保留R1至R3和辅助脚本问题，原始失败日志留在服务器归档。

状态为`PASS / LIMITED-SCOPE`；H2-04仍`PARTIAL`。真实公出、设备、200人浏览器和性能未验，出勤、异常和工资合并未接入。
