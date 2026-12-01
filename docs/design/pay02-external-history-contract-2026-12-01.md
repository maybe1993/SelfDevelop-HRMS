# PAY-02外部原工资保存与读取约定

本批承接《PAY-02旧期初逐月来源补齐草案》，应用基座 `7f509f4`。范围是外部原系统工资的独立保存、员工对应、核对历史和业务读取，不新增HTTP入口或页面，不接工资采用，也不更改原期初、原工资、税费、收回或退款记录。状态 `PREPARED_NOT_RUN`：代码和服务器检查准备已写，尚无本批运行结果。

## 已有能力怎样复用

现有 `AnnualPayrollRecord` 对应真实系统工资采用，不能当迁入表。现有个税期初保存累计参数，不能证明逐份原工资。已有 `annual_opening_source_review.normalize_opening_sources` 能核对系统工资与外部来源结构、项目、月份及合计，但自身不读写数据库或验证文件。

本批增加 `legacy_payroll_sources.py`，复用现有来源规则的金额、月份、身份格式检查和现有HMAC签名方式。外部收入和税费以 `NUMERIC(18,2)` 保存，原始核对内容另存快照，快照金额统一为到分的字符串，不采用浮点金额。

## 四张新表和0057迁移

| 表 | 保存内容 |
|---|---|
| `legacy_payroll_employee` | 原系统编号和原员工编号，组合唯一 |
| `legacy_payroll_employee_version` | 本系统员工、对应依据、说明、经办、处理编号、保存时间和前版摘要；更正只新增版本 |
| `legacy_payroll_wage` | 原工资单稳定身份和明确核对的统一身份；同一原工资不能换批次或换系统再建一份 |
| `legacy_payroll_wage_version` | 原月份、收入与年度款、个税和个人缴费、文件摘要与定位、收入项目、HR核对说明、经办及前版摘要；旧版本保留 |

迁移为 `0057_legacy_payroll_sources`，前版 `0056_annual_recovery`，只新增这四表、约束和查询索引，不更新旧表、旧数据或原迁移。降级不删除外部历史，沿用项目已有的保留历史原则，由恢复方案另外处理。

原系统、原员工和原工资编号按明确的字符串身份处理，去掉两端空格，但不猜测大小写或别名相同。跨系统确属同一原工资时，由调用方提供已核对的 `original_identity`，本库以其摘要唯一去重。编号本身不能借更正随意换成另一来源；金额、材料或员工对应的更正必须有新版本，不能覆盖旧版。

同一文件摘要与同一行/页内具体定位已用于另一原工资时，保存也会拒绝，避免仅改系统名、工资单号或批次重复迁入。同文件的不同真实工资行可以分别保存。程序不能识别“第2行”和“第二行”等不同文本是否指向同一处；上传/定位接口接入时仍须提供明确统一的行或项目定位，不能以文本别名代替原身份核对。

## 内部调用契约

以下函数不提交事务；均由调用方决定提交或整笔回撤。它们不是可直接开放给浏览器的权限入口。

### `save_employee_mapping`

传入数据库事务、原系统和原工号、本系统员工编号、对应依据、原因、真实经办编号、处理编号和已读版本摘要。初次保存 `expected_digest=None`；更正必须传当前摘要。返回 `(version_row, idempotent)`。

相同处理编号和相同内容重试，回读原版本；编号改用于另一员工或另一份内容会拒绝。原对应关系变化后，相关工资不能自动换员工继续使用，必须逐份另存工资核对版本。原员工的历史读取只返回原属于该员工的版本，不下发更正后另一员工的版本内容。

### `save_external_wage`

必需参数：

- `mapping_id`、`mapping_digest`：先读取的当前员工对应版本；过期时拒绝。
- `wage_key`：原工资单编号；`original_identity` 可选，只能由已核对的服务端对应关系提供，不能直接相信浏览器随填的别名。
- `request_key`、`expected_digest`：处理编号和已读工资版本摘要；初次为空，更正必须匹配当前版本。
- `actor_id`：由真实登录取得，不能从表单任填。
- `document_content`、`document_reference`、`locator`：实际文件字节、受控文件引用及具体定位。服务计算SHA-256，不接收表单自己声称的文件摘要；这里只存摘要和引用，不把文件字节写入数据库或Git。调用方必须在提交前可靠留存原文件，未来采用前仍须核对受控引用实际可取。当前没有上传、下载或文件保管接口，不能声称该能力已完成。
- `payload`：下面规定的完整原工资内容。

`payload` 的顶层字段必须完整：

```text
period, gross_income, net_paid, income_items,
income_tax, si_employee, hf_employee, tax_reference,
mapping_reference, review_reference, reason, import_batch, no_annual_income
```

每个 `income_items` 保存：

```text
item_key, original_item_id, label, mapping_reference,
item_type, purpose, basis, amount
```

`item_type` 必须是 `income`，`basis` 是 `pre_tax`；`purpose` 必须明确为 `annual_concentrated`、`regular` 或 `other`。只有明确核对为 `annual_concentrated` 的原税前项目才送入年度来源，不按项目名称猜测。全部原收入项目合计须逐分等于 `gross_income`；原实发和税费分别保留，不拿净付款代替年度收入，也不在本模块推算实际应收回额。金额、原月份、对应依据、税费说明或文件缺失时拒绝，不能默认0。

返回 `(version_row, idempotent)`。同一原工资只有一条版本链，重复批次或未带当前摘要的另一请求不能再建来源。原对应仍匹配时，相同工资请求重试回读原版本；对应关系已改变的旧请求继续拒绝。服务只新增根记录或版本，不创建 `PayrollTask`、`PayrollDetail`、`AnnualPayrollRecord`，不直接发钱、收款或退款。

### `employee_history`

`employee_history(db, employee_id, year)` 核对签名和版本连续性，返回该员工对应历史及该年度原工资版本。`current_for_review` 只是本库当前版本和员工对应仍匹配，不表示该员工真实世界全部原工资已齐、已接入期初或已经采用。

原工资金额列、快照、文件摘要、经办、保存时间和前版摘要均入签名。内容被直接改写、历史断版或对应不一致时拒绝读取，不把损坏资料当空记录继续。

### `historical_wages_for_review` 与 `verified_historical_sources`

前者返回本库已核对、当前可用的外部工资行列表。后者供系统内适配器调用：

```python
bundle = await verified_historical_sources(db, employee_id, year, through_period)
# bundle顶层仅有以下两个字段
bundle['expected_wages']
bundle['historical_wages']
```

`expected_wages` 使用现有 `HEADER` 字段加 `annual_item_keys`；`historical_wages` 严格遵循现有 `COMMON | HISTORICAL`，收入项目遵循 `ITEM | {'original_item_id'}`。没有伪造的本系统任务编号、明细编号或锁定状态。统一 `original_identity` 固定，原 `original_record`、原项目编号及项目对应依据留存；同一原工资与项目的身份不会因批次或计划变化自动重编。

文件、税费及原收入摘要由保存资料生成，不能为强行拼接另一来源随意改成相同摘要。系统内和外部资料若声称同一身份但依据不一致，应保留待核对，不能自动相加或挑一份。`expected_wages` 是本库已提供的来源清单，不能证明未提交的公司旧资料完整；调用方须与系统内完整工资清单、HR声明的完整原资料和原期初合计共同核对。没有原工资的员工继续待核对，不能单靠空结果确认0。

### 供0058保存和历史回读的明确版本引用

`external_source_references(db, employee_id, year, through_period)` 返回当前完整外部清单的引用。每条恰有5个字段：

```text
wage_id, version_id, digest, mapping_version_id, mapping_digest
```

0058可将这些实际回读的编号和HMAC签入自己的核对记录，不复制来源模型，不由浏览器提交一份“已核对”字典代替真实读取。

`historical_sources_by_reference(db, employee_id, year, through_period, references, *, require_current=False)` 返回 `(bundle, current_bool)`。它按引用读取实际版本，核对原工资身份、完整前版链、签名、员工、年度和接续月份，再生成同样的两字段bundle。

- `require_current=False` 可读出原核对版本：后来合法更正后，旧材料、金额和经办继续保留，`current_bool=False` 说明不能当作最新来源再采用。
- `require_current=True` 还要求整个引用集合与当前完整外部清单相同；更正、新增或遗漏任何一份原工资都会拒绝，新增一份“本月没有年度款”的0来源也不能忽略。

当前来源变更使用 `LegacyPayrollSourceChanged`，继承 `LegacyPayrollSourceError`；历史资料损坏、签名或归属不符使用基类拒绝，不能把损坏当成当前0或只有新旧版本不同。0058的历史完整性核对与当前可采用状态应分别保留，不因合法新版本而覆盖原核对记录。

## 后续接口必须保留的权限和事务边界

本基础只验证数据库中员工存在、经办账号活跃及资料一致性；没有HTTP入口，不能宣称功能权限、人员范围或金额隐藏已经验收。后续接口必须自行完成：

1. 正常登录，核对已有薪资维护功能、读取功能及工资金额显示许可。员工只能看本人应开放的内容，其他人按角色人员范围；显示许可不能扩大功能或人员范围。
2. 员工对应更正涉及原、新员工时都核对范围；工资原明细读取仍需原工资权限。金额隐藏时，不能返回原金额列、快照、完整税费或来源bundle，不能只隐藏页面。
3. 保存的经办编号来自实际登录；所有来源写入和真实等待完成后，再核对当前登录、角色、范围及原来源，随后提交。同事务任一步失败都回撤。不要把 `actor_id` 的数据库存在检查当作完整登录认证。

`lock_sources` 使用本模块独立事务闸，读取使用同闸共享锁，避免一份结果混入不同版本。需要保存的协调器必须先取本模块写闸，再取得员工或原工资等业务锁和读取本模块；不要先持共享读取锁再与另一读事务互相升级等待，也不要先锁员工再反过来等待来源闸。它不代替既有工资锁，不自行取得原考勤输入闸。最终账号复核仍沿项目已确认的锁顺序和忙时整笔回撤规则，不在此模块新增认证旁路。

## 尚未完成的衔接

HTTP读写、受控文件保管、页面、公司真实原资料盘点、期初来源核对记录持久化、工资采用和收退链、权限与等待中收权、服务器完整、Safari和正式发布仍由后续批次完成。该基础不能关闭PAY-02，也不改变原47项、H2-04 PARTIAL或已锁工资保护。
