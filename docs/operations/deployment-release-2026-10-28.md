# 部署整改交付记录（2026-10-28）

**本次部署整改：PASS / LIMITED-SCOPE。** 已启用干净发布版本 `fdb6039-20261028-r1`，测试与实际运行镜像一致，运行密钥已轮换，旧登录已撤销并保存，带旧密钥的镜像已从当前服务器移除。本结论不代表所有人事业务已经验收。

## 1. 本次做了什么

用户确认方案后执行了以下工作：

- 先在服务器受保护目录保存源码、配置、数据库备份和切换前的镜像记录；备份没有下载到本地或进入 Git。
- 从核对后的源码构建 API、web 镜像，使用固定发布标签，并记录实际文件清单及镜像 ID。
- 镜像只包含应用和依赖，运行口令由服务器配置在启动时注入；检查未发现镜像环境中带应用运行密钥，应用目录中无 `.env`、AppleDouble 或本地口令文件。
- 测试入口必须指定待检查镜像，测试数据库和 Redis 都为独立临时环境；应用源码、迁移直接来自镜像。
- 部署入口不再自动拉取、clone 或 reset 本地修改，改为核对上传清单，分为构建、启用及回退三步。镜像与通过的测试记录不一致时拒绝切换。
- 修正 production 模式的连接池参数组合：NullPool 不再接收只适用于队列池的参数。业务计算规则未改。
- 切换 API/web，保留原数据库结构；只重新加载 HRMS 容器内 Nginx，没有操作宿主机既有 nginx 或 new-api。
- 协调轮换数据库口令、Redis 口令、应用密钥和 CSRF 密钥，新连接有效，旧数据库及 Redis 口令均确认被拒绝。
- 本地 Safari 用 admin、E002 重新登录并检查实际页面。

## 2. 实际运行版本

| 内容 | 本次记录 |
|---|---|
| 发布标签 | `fdb6039-20261028-r1` |
| API 完整镜像 ID | `sha256:e4685daa06e36eb5e66cc57f31edb621676709209b9f9cc47b27c11af86b27cb` |
| web 完整镜像 ID | `sha256:f1eaa2facdd89ab76cfc5704fc4f0eb567e7fce571774195e64f0fa60419aa41` |
| 源码清单 SHA256 | `f6a27a0ccc6675e2fa6209954e7d6cece94fe94a8d9cbf56833899037fe37e2a` |
| 数据库迁移 | `0016_w18_att_settings (head)`，与切换前相同 |
| 运行容器内源码修改 | 无，已核对 `docker diff`；未再向运行容器临时复制代码 |
| 入口 | `http://47.103.70.98:8080` |

标签前缀来自原提交 fdb6039。发布构建发生在本次 Git 归档之前，源码清单明确记录 `includes_uncommitted_changes=true`，这是部署当时的事实。因此以完整文件清单和镜像 ID 为本次来源依据，不能把标签误读为已经提交到 Git 的新版本。后续按用户要求将代码、文档及去敏测试证据整理入库；含口令的原始脚本、进度原件、原始压缩包和浏览器截图仅保留本地，未加入仓库。

[发布与测试记录](../testing/takeover/release-2026-10-28/release-records.json)、[最后检查结果](../testing/takeover/release-2026-10-28/final-check.json)。

## 3. 验证结果

| 检查 | 实际结果 | 边界 |
|---|---|---|
| 旧连接池问题复现 | 旧镜像运行新增用例：1 failed、1 passed；production 构造确实报错 | 断网，不连业务库 |
| 独立空库迁移 | 0001→0016 成功 | 使用最终镜像原件，未挂应用源码 |
| development 模式 | 744 passed、1 warning | 原有 742 项加 2 个连接池用例 |
| production 模式 | 744 passed、1 warning | 同一组用例在另一模式重测，不是 1488 个不同用例 |
| 完整应用健康检查 | 两模式 /healthz、/readyz 均 200，数据库及 Redis 均 ok | 真实临时数据库和 Redis |
| 薪资折算 | PASS：21.75、1.5/2/3、日薪时薪及逐人年薪差异 | 不代表所有工资方案验收 |
| 前端 | 4 个文件、94 项通过 | Compose 构建阶段执行 |
| 前端发布产物 | 5 份静态文件逐份内容一致 | 确认测到的构建产物就是发布文件 |
| 发布门槛反例 | 故意提供另一镜像的测试记录，被拒绝 | 容器 ID 与 `.env` 内容均未变化 |
| 同版本再次启用 | PASS，API/web 容器 ID 保持不变 | 没有无故重新创建容器 |
| 最终服务器 | 5 个 HRMS 服务 healthy；首页、/healthz、/readyz 均 200 | 是新镜像的实际服务 |
| 共存服务 | new-api 容器 ID 不变；宿主 nginx active | 未向它们部署或重启 |
| 临时测试容器 | 无残留 | 仅清理本轮识别出的资源，没有全局 prune |

pytest 有 Starlette/AnyIO 弃用提示，启动时还提示异步循环范围未配置；未因此降低断言。自动回退代码已补齐失败返回，但本轮没有制造真实服务故障或恢复业务数据库来演练回退，不宣称所有故障恢复场景已验收。

[旧版本失败用例](../testing/takeover/release-2026-10-28/db-regression-before.txt)、[最终后端输出](../testing/takeover/release-2026-10-28/api-tests.log)、[最终前端输出](../testing/takeover/release-2026-10-28/web-tests.log)、[切换过程](../testing/takeover/release-2026-10-28/activation.txt)。

## 4. Safari 实际操作与显示

使用本地 Safari 27.0.1，保留用户当前桌面窗口。显示菜单的“实际大小”为禁用，本轮没有改变缩放。截图像素包含浏览器工具栏，不能等同于网页 CSS 尺寸；未模拟其他分辨率或移动端。

- 轮换后明确撤销旧登录，Safari 刷新后回到登录页，确认旧页面中的账号文字不能当成仍已登录。
- admin 重新登录，打开工作台、考勤设置，10 个页签完整可见，考勤周期仍显示原有未锁定状态。
- E002 重新登录，打开员工中心、本人考勤明细、我的申请；打开申请弹窗后取消，未提交申请。
- 取消后弹窗已关闭，仍可访问员工页面。本轮没有编辑或锁定考勤设置，没有计算或锁定工资，也没有代替用户审批。

旧登录失效截图（截图仅保留本地：`../testing/takeover/release-2026-10-28/safari-old-session-expired.png`）、管理员设置页（截图仅保留本地：`../testing/takeover/release-2026-10-28/safari-admin-settings.png`）、员工考勤页（截图仅保留本地：`../testing/takeover/release-2026-10-28/safari-employee-attendance.png`）、申请弹窗（截图仅保留本地：`../testing/takeover/release-2026-10-28/safari-employee-request.png`）、[浏览器检查记录](../testing/takeover/release-2026-10-28/browser-check.json)。

## 5. 运行密钥与旧镜像处理

轮换范围为 POSTGRES_PASSWORD、DATABASE_URL 中的口令、REDIS_PASSWORD、REDIS_URL 中的口令、SECRET_KEY、CSRF_SECRET。没有改 admin、E002、emp01 的测试账号口令，也没有改服务器 root 凭据。

数据库角色、服务器配置及 PostgreSQL/Redis/API 容器已协调更新。新数据库和 Redis 连接通过；旧口令明确认证失败，而非只因网络不可达。本地交付资料不含新旧运行密钥。

验证发现 Redis 会保留登录记录，所以没有仅凭更换应用密钥或重启 Redis 就宣称旧登录已退出。本次明确撤销 1 个 session 键及 1 个 csrf 键，并保存 Redis 当前状态，防止旧登录随缓存恢复。之后才完成 Safari 双账号重新登录。此操作只处理 HRMS 登录记录，没有清空业务数据库，也不代表 S02/S03 的账号改密及强制改密问题已经修复。

带运行密钥的旧镜像 `bd3e4cd8b228…` 已从当前 Docker 环境移除，并确认无法再通过该 ID 读取。它没有记录的 RepoDigests，但这不足以证明从未导出或分发，**外部副本范围仍 NOT VERIFIED**。本次轮换已使旧数据库和 Redis 口令失效；不声称已经清除所有可能的外部副本。

[密钥轮换结果](../testing/takeover/release-2026-10-28/rotation.txt)、[登录撤销结果](../testing/takeover/release-2026-10-28/session-revocation.txt)、[包含持久保存和旧口令拒绝的最后检查](../testing/takeover/release-2026-10-28/final-check.json)。

## 6. 回退与后续发布

受保护资料在服务器 `/opt/hrms-release-backups/fdb6039-20261028-r1`，目录仅 root 可访问，配置备份权限为 600；数据库备份非空，未执行恢复演练。

切换前保留了修正后的旧镜像用于失败回退。密钥轮换与 Safari 验证后，带密钥旧镜像已移除，`rollback.json` 与 `env.before` 改为指向当前已验证的干净发布及在用配置。切换前源码、数据库和旧配置另行保留为历史备份；**旧配置中的口令已失效，不能直接覆盖回来**。

以后发布应使用新的唯一标签和新的受保护资料目录，保留当时健康版本作为回退点，先按清单上传，再执行：

```bash
IMAGE_TAG=<新唯一标签> bash infra/scripts/deploy.sh build
API_IMAGE=<待发布的完整镜像ID> TEST_REPORT=<本次目录>/api-tests.json bash infra/scripts/run-tests.sh
# 完成对应前端构建、测试及产物核对，保存 web-tests.json
IMAGE_TAG=<新唯一标签> bash infra/scripts/deploy.sh activate
```

以上命令依赖该次目录中的源码清单、镜像检查、测试记录和回退资料，缺失会停止。不要重用已发布标签，不使用带运行配置的容器 `docker commit`，不要改为执行仓库 reset。当前回退命令只恢复记录的镜像和配置，不自动回退数据库；涉及以后新增迁移时需另审兼容和恢复安排。

## 7. 本次遇到但已处理的执行问题

1. 前端重复联网安装时区资料等待过久。基础镜像实测已有所需文件，改为先检查、缺少才安装，并取消忽略失败。版本标签放在最终层，减少无意义的依赖重建。
2. 独立 Docker build 默认使用旧构建路径，CLI 又缺少外置 buildx。前端测试统一改用已可用的 Compose 构建器，无需安装额外工具；最终产物已逐份比对。
3. 密钥轮换预检中的非 root 进程无权读取服务器受保护配置，预检即停止、未改密钥。确认尚未进入轮换后，改用断网且只读的 root 临时进程读取；密钥始终未输出。
4. Mac tar 的来源扩展属性产生忽略提示；文件内容清单和镜像检查均通过，未发现 AppleDouble 文件混入。后续打包可加 `--no-xattrs` 避免此类提示。

## 8. 原问题状态

- **L01：CLOSED**。源码、最终镜像、测试记录、运行镜像 ID 已统一；重复发布和错误镜像拒绝有实测证据。
- **L02：PASS / LIMITED-SCOPE**。当前镜像不含运行密钥，旧镜像从本机移除、旧密钥失效、旧登录撤销已完成；外部副本范围未确认。
- **S07 的连接池参数问题：PASS / LIMITED-SCOPE**。旧用例失败，新镜像两模式及真实连接均通过；未做压力测试。
- **S08：本次部署路径已整改**。更广泛的真实故障注入与恢复演练未执行，不能一并记作全部通过。
- D1–D3 及其他业务、安全审查项继续按原清单处理，本次没有改变其结论。
