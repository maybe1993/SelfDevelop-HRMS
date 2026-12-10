# 人事档案附件和商业保险角色证据

清单为 `route-delta-fba37dfe.json` 的 7 项新增入口，基线 `94ed92bc`，清单版本 `fba37dfe`。只读候选工作树当时位于 `6ea9d1f8`。两模块各自的 API 和专项测试文件在其历史受测版本、`fba37dfe` 和 `6ea9d1f8` 间内容一致。商业保险以来的共用登录逻辑已有变化。候选发布前记录在 12 月 10 日 23:47:06 回查时仍为 `RUNNING`，工作树内尚无这 7 项在候选整套的终态报告。以下通过结论按报告的实际版本记载。 [候选记录](../server-candidate-check/release-preflight-fba37dfe.md)

## 人事档案附件（5 项）

服务器 `0d9668a5`（`webpay-0d9668a5-api-r1`）在 `development`、`production` 各 25 项通过，报告列入 `test_personnel_attachments.py`。该文件有 8 项实例，其中权限测试展开为 5 项。夹具使用真实登录、Cookie、隔离 PostgreSQL 和 Redis。`role_login` 会断言普通角色，多个角色场景通过修改同一合成账号的角色和重新登录验证。 [服务器回执](../permissions/attachment-bank-timezone-0d9668a5.json) · [专项测试](../../../apps/api/tests/test_personnel_attachments.py#L55) · [角色登录](../../../apps/api/tests/test_insurance_piecework_visibility.py#L13)

| 入口 | 已有服务器实际证据 | 待核对 |
| --- | --- | --- |
| `GET /api/v1/hr/employees/{employee_id}/attachments` | 普通全公司 HR 完整读回私有及已分享两项元数据。部门 HR 能打开本人档案并读到初始空清单，上传后以该账号另一份 Cookie 读回完整元数据。普通员工调用 HR 清单 `403`。授权只读 `200`。仅有合同附件权限、证件脱敏或缺少其他敏感资料查看权时 `403`，其他部门 `404`。拒绝响应检查无样本文件名。 | 部门 HR 对同部门另一位员工的非空清单。只读成功样本现有断言为状态码，待核对完整元数据内容。 |
| `GET /api/v1/hr/employees/{employee_id}/attachments/{attachment_id}/download` | 普通全公司 HR 成功下载私有附件并核对原始字节。请求当前员工档案中的他人附件返回 `404`。部门 HR 上传后以同账号独立 Cookie 下载 `200`，原始字节一致。授权只读 `200`，新增 1 条下载审计；其他部门 `404`，上述三个无权限或字段不完整情形 `403`，均无下载审计。 | 部门 HR 下载同部门另一位员工的原件。只读成功样本补测原始字节，普通员工的 HR 下载拒绝目前由同一权限门槛源码支持。 |
| `POST /api/v1/hr/employees/{employee_id}/attachments` | 普通全公司 HR 针对明确员工保存私有、明确分享及他人材料，正常返回 `201`。省略 `visible_to_employee` 保存为私有。部门 HR 在本人的档案保存，另一次登录读回元数据和原件。并发重复提交保留一份记录及原分享选择。只读 `403`，其他部门 `404`，上述三个权限或字段不足情形 `403`，目标原附件唯一且编号保持。 | 部门 HR 针对同部门另一位员工上传及独立读回。普通员工的 HR 上传拒绝目前由源码支持。 |
| `GET /api/v1/my/personnel-attachments` | 普通员工仅看到本人已分享附件的 `id`、`filename`、`size_bytes`，无 `visible_to_employee`。传入他人员工号作为查询参数时也只返回本人已分享项。本人私有附件、默认私有历史样本及他人已分享附件全部排除。响应带 `no-store`。 | 如需完整角色矩阵，核对仅有后台只读权限、没有 `portal:access` 的账号被拒。 |
| `GET /api/v1/my/personnel-attachments/{attachment_id}/download` | 普通员工下载本人已分享文件，原始字节、媒体类型、附件响应及 `no-store` 已核对。本人私有及他人已分享原件均返回 `404`。审计只记录实际成功的 HR 和员工下载。 | 如需完整角色矩阵，与本人列表合并核对没有 `portal:access` 的账号。 |

人员范围和分享设置分别控制。服务器上传必须由 URL 明确给出 `employee_id`，按当前账号负责范围检查，解析附件后再检查一次。没有用于默认选员工的参数。`visible_to_employee` 默认 `false` 已有 API 实测，控制目标员工本人是否能看见该份附件。候选网页源码从已打开的花名册档案取 `detail.id`，以员工编号装载附件组件。`0d9668a5` 的服务器网页测试共 37 项，其中附件组件 2 项使用模拟 API，确认每份默认私有、可单独勾选分享、选下一份恢复私有，以及员工仅有本人列表和下载按钮。这个回执没有验证实际花名册切换两位员工时的上传归属。 [上传接口](../../../apps/api/app/api/personnel_attachments.py#L155) · [花名册](../../../apps/web/src/pages/HrRosterPage.tsx#L206) · [服务器网页回执](../permissions/attachment-bank-timezone-web-0d9668a5.json) · [网页断言](../../../apps/web/src/test/personnel-attachments.test.tsx#L28)

## 商业保险（2 项）

服务器 `659a2b49`（`commercial-cover-659a2b49-api-r2`）在 `development`、`production` 各 27 项通过，包含一次真实登录的商业保险综合用例。首次 `6dbf0667` 的 26 通过、1 未通过留存。首次用例把全公司角色当作仅本人，复验先验证全公司范围，再改为仅本人并重新登录。 [服务器复验](../commercial-coverage/api.json) · [首次结果](../commercial-coverage/api-first.json) · [专项测试](../../../apps/api/tests/test_supplemental_coverage.py#L19)

| 入口 | 已有服务器实际证据 | 待核对 |
| --- | --- | --- |
| `GET /api/v1/insurance/supplemental-coverage` | 普通社保管理员在全公司范围读回本人登记，查另一人 `200`。改为仅本人后重新登录，本人仍读到 1 条，范围外 `404`。社保只读角色读取同一条保障的保险公司。只有员工中心权限的员工即便查本人也 `403`。 | 部门社保管理员读取同部门另一位员工的非空记录，以及对外部门实际存在的登记查不到保障字段。历史范围外员工没有预先登记的商业保险样本。 |
| `POST /api/v1/insurance/supplemental-coverage` | 普通社保管理员以全公司角色为账号关联员工保存，两个同时提交均 `200`、结果相同，GET 读回总数 1。同一请求内容改变 `409`。仅本人范围写范围外 `404`，只读对本人写 `403`。登记前后社保、公积金试算相同。 | 为同部门另一位员工登记后的独立读回。只读及外部门拒绝后，未有第二份正常登录读回两人的商业保险数据或核对记录未变的断言。普通员工直接登记返回 `403` 来自 `insurance:write` 门槛源码，未有该 POST 的历史实测。 |

API 查询、登记均要求明确指定员工并应用当前角色的员工范围。网页源码开始时未选员工，以 `insurance-coverage` 加载人员选项，手动选择后才查询和登记。历史网页回执 `05a15e63` 包含模拟接口的可登记和只读检查。另有 0093 合成站 Safari 历史记录，员工选项只有该社保管理员负责的 E002，实际登记后用只读账号回看，未见登记按钮。 [服务器网页回执](../commercial-coverage/web.json) · [历史合成站操作](../commercial-coverage/README.md) · [接口](../../../apps/api/app/api/supplemental_coverage.py#L40) · [选人代码](../../../apps/web/src/components/SupplementalCoveragePanel.tsx#L81)

## 建议补齐的最小服务器检查

1. 人事档案附件用 1 个隔离综合用例。普通部门 HR 关联员工 A，为同部门员工 B 上传一份默认私有和一份明确分享的合成附件。以独立的授权只读账号核对 B 的元数据、两份原始字节和下载审计。员工 B 核对只有已分享件可列出和下载。为外部门员工 C 预置附件，复用历史权限场景核对列表、原件、上传返回，并在独立登录中确认原附件及审计条数。把员工的 HR 下载、上传拒绝加入同一用例。仅后台只读的账号可同时检查两条员工本人入口是否要求 `portal:access`。
2. 商业保险用 1 个隔离综合用例。普通部门社保管理员关联 A，为同部门员工 B 登记，预置外部门员工 C 的登记。以独立只读角色核对 B 的保障记录和可见字段，再用部门角色核对 C 查、写均 `404`，只读写和员工直接写均 `403`。另一次有权登录读回 B、C 的记录集合、内容和条数，确认拒绝保存没有产生写入。沿用历史用例的重复办理及缴费预览核对。
3. 两项按最终候选镜像在服务器两种设置运行，逐项保存受测版本、断言结果和独立读回。如果同版整套报告包含上述历史用例，把它列为历史用例在该版本的覆盖，再补现有断言缺口。若验收范围包含页面选人，在服务器网页测试各补 1 项，核对花名册从 A 切到 B 后上传请求落在 B 的档案，以及商业保险选人前不发查询或登记请求，选 B 后查询和提交都使用 B。
