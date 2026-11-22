# 日报单列外出分钟验证资料

最终范围为`PASS / LIMITED-SCOPE`，H2-04仍`PARTIAL`。本目录仅保存去敏结论和源码哈希，不保存口令、账号摘要、数据库原始行、浏览器窗口内容或截图。

| 文件 | 用途 |
| --- | --- |
| preflight.json | 实施前只读核对，所列旧版本是当时状态 |
| source-manifest.json | R8构建清单，基于5a59c21加本批修改 |
| source-test-closeout.json | 253份运行文件与106份测试文件的SHA-256 |
| api-audit.json、api-tests.json | R7完整API镜像审计及两模式完整验证；R8沿用同一镜像ID |
| api-reuse.json | R7与R8清单仅两处Web文案变化，API和测试字节未变的证明 |
| targeted.json、quick.json | 同一API镜像两模式专项与快速测试结论，不与完整测试相加计数 |
| web-audit.json、web-tests.json | R8最终前端审计、完整回归及5份发布产物比对 |
| safari-local-checks.json | 本机隔离Safari检查结论及AX文件哈希；原始资料不上传 |
| formal-safari-local-checks.json | 部署后正式双账号只读、100%实际大小的本机核对结论 |
| gate.json | 正式切换前的测试、隔离数据、来源和镜像门槛 |
| verification.json | 正式检查、原39表原字段/账号一致、临时资源清理后的结论 |

各轮原始服务器测试日志留在对应受限发布目录；最终提交、交付档案哈希及再次封存结果在服务器R8目录`final-verified.json`，不为写入自身提交号而循环提交。本机原始浏览器证据位于项目已忽略的`tmp/outing-daily-safari/`。

完整过程、失败修正及未验证范围见[交付记录](../../operations/public-outing-daily-basis-2026-11-21.md)。
