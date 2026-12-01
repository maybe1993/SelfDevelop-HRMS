# 逐月外部工资原件位置的日常办理接口

状态：`PREPARED_NOT_RUN`。基于`ab71b63`的独立分支，只增加日常读写入口及正常业务用例，复用0057外部来源、0059原件保管、0061关联历史和既有角色。不运行本地或服务器测试，不独立部署，不改原工资或金额采纳规则。

## 当前界面缺口与本批范围

现有“工资原件”页面能登记、保管、按权限查行和下载；0061能在内部关联并回读，但此前没有普通办理接口。原年度期初核对遇外部资料仍保持待办理状态。本批补已有外部工资的逐月关联入口，供工资方案页新增独立面板：经办选择旧工资、已保管原件及实际工作表位置，登记或另存更正，再读回历史。

本批不新增0057原始金额录入页面，不把关联成功当作年度款已采用；外部历史工资的完整来源登记、年度期初核对与最终工资采用仍按原范围后续衔接。旧0057/0058记录、0059原字节、0061旧关联和已锁工资均保留。

## 角色和显示

| 操作 | 沿用的许可 |
| --- | --- |
| 查看逐月工资及其关联历史 | `payroll:read`、`payroll:document_read`、工资金额在`payroll`场景完整可见，且员工在当前人员范围内 |
| 登记或另存更正关联 | 查看条件，加`salary:write`和`payroll:document_register` |
| 仅能保管文件的角色 | 仍走现有原件页面；没有完整查看和工资维护条件时，不显示关联登记/更正操作 |
| 只读薪资角色 | 可读已授权的工资和历史，`can_link=false`，不显示登记/更正 |

经办编号从实际登录取得。所有关联写入和历史回读完成后，复用原件接口既有末端账号复核，刷新角色和人员范围，再提交；来源写闸先于业务锁。读取也在返回前重新核对当前登录和范围。新入口不设测试旁路，不新增权限码或硬编码账号。

只回页面核对所需的原工资金额、原项目和位置；不返回原文件字节、文件名、表名、整份证据、原税费凭据、公式缓存或其他人员内容。整份下载仍由现有原件入口独立核对；某条工资已关联不等于可下载整个文件。响应沿用私有、不缓存设置。

## 读入口

`GET /api/v1/hr/employees/{employee_id}/legacy-payroll-document-links?year=2026&month=11&page=1&page_size=20`

`year`必填；`month`可省，省略回`null`并列本年各月。每页按“原工资版本”分页，不是按月分页；同月多份不同工资、同一工资的新旧版本分别保留，按月份、原工资编号和版本顺序排列。`page_size`默认20、最大100。

顶层固定返回：`employee_id/year/month/page/page_size/total/items/can_link/can_register_originals/payroll_integration/message`，其中`payroll_integration=false`。每项包含：

```text
wage_id, wage_version_id, source_version, source_digest,
period, source_system, original_wage_key, source_current, source_complete,
amounts: gross_income, net_paid, income_tax, si_employee, hf_employee,
income_items: item_key, original_item_id, label, purpose, amount,
no_annual_income, expected_previous_digest, can_link, status, message, links
```

金额是到分的字符串，不转float；项目编号是非空字符串。`source_current`说明是否当前来源，历史补档不因它为false就自动禁止，而由每项`can_link`决定。`source_complete=false`时金额为`null`、项目列表为空、无年度款标记为`null`，不当作0或无年度款；界面只提示待核对，不显示可保存操作。来源整体签名无法验证时按原来源规则返回409，不拼不可信身份行。

`links`从旧到新，每项：`id/version/digest/previous_digest/document_id/positions/created_by/created_at/reason/integrity_verified/current_for_review/status/message`。只有`integrity_verified=true`才回位置，否则`positions=null`；签名完整但实际原件暂不对应的记录保留待核对提示。状态为`UNLINKED/LINKED/HISTORY/NEEDS_REVIEW`；机器值保持原样，页面用通俗说法展示。

## 登记及更正入口

`POST /api/v1/hr/employees/{employee_id}/legacy-payroll-document-links?year=2026`

```text
wage_version_id: 明确选择的旧来源版本
expected_wage_digest: 从读入口取得
document_id: 已保管原件的UUID
positions: 下述完整实际位置
request_key: 本次处理的稳定编号，不超过128字
reason: 本次核对或更正说明，不超过500字
expected_previous_digest: 读入口取得，首次为null
```

位置结构严格复用0061：

```text
wage:
  sheet_index, row,
  employee_number_kind(original/system), employee_number_coordinate, period_coordinate,
  amounts:
    gross_income/net_paid/income_tax/si_employee/hf_employee:
      coordinate, label_coordinate
items:
  sheet_index, row,
  employee_number_kind, employee_number_coordinate, period_coordinate,
  item_key, original_item_id,
  identity_kind(label/original_item_id), identity_coordinate, amount_coordinate
```

API工作表序号从0起，行号从1起；页面应显示“第几张表”从1起并转换。金额和工号在对应数据行；月份可以明确指向其表头格。所有原项目都要有位置；多行、多表、隐藏表仍按真实位置核对。表头支持规则沿0061，不新增手工金额字段、推算或取整。

成功固定201：`{id,idempotent,link,payroll_integration:false,message}`，`link`与读入口的历史项完全同结构。相同处理编号和原内容重试回读原记录；更正用新编号、原因及最新前版摘要，追加新关联，不能清空或删除旧历史。历史旧来源可补档，结果仍为`HISTORY`，不能当当前工资采用。

资料未齐、原件不符、原位置或已有记录需重新核对时409，提示保留旧工资和原件；读取组件暂不可用时503。前端只提交位置、说明、原件编号及已读版本信息，不能自己申报金额。正常角色显示由`can_link`及每项完整性决定，不从按钮是否出现推断后端授权。

## 九项正常服务器待跑用例

新增`test_legacy_payroll_document_links_api.py`：普通非超级薪资经办正常保管原件、保存/回读和重复点击；只读角色和仅原件登记角色的显示；两个月各自关联；同月两份原工资并存和分页；同一保管文件两条实际工资行分别关联；另存更正后旧关联保持；旧来源合法新版本与旧版本并存；新版本已有原件后给旧版本补档。全部用真实Cookie、实际员工和数据库记录，原工资税费逐字段保持，不设计攻击、收权等待或特别构造的越权场景。

已有0057来源由既有服务作为正常历史资料准备，不冒充本批已有金额录入网页。文件登记和所有新关联读写均走普通角色的实际接口，正常角色通过原角色设置授予。原件及来源历史清理复用原准备的明确ID，未修改旧测试断言。源码只做AST和差异检查，实际两种服务器设置、页面和日常办理结果由主任务统一验证。

两种服务器设置各通过 44 项，覆盖薪资经办按员工、月份登记原表位置，重新核对后另存更正、原版回读、跨月查看和普通角色的只读权限。原工资和税费保持。[登记与查阅复验](salary-profiles/original-file-scope/api/monthly-document-registration.json)
