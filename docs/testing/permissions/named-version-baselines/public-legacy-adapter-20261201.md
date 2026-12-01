# 公出豁免十路径的旧模拟测试衔接

本批从最新整合头 `7607962` 接续，原共用测试工具 SHA-256 为 `c6c255d480603ac6bfeff5034bf16cf45c4887020fe7fce648915099b2cae664`，已包含税务、账号及排班限制十路径的衔接。只改测试工具、新增十项独立边界及说明，不覆盖这些已有修改，不改应用，也不在本地或服务器执行。

生产修复另为 `7a1c5b8`，六项真实登录的停止及重试正向另为 `652492f`，由主负责人分别审阅整合。本分支只交旧模拟衔接，不用它代替这些真实 Cookie 检查。

## 十条精确支持范围

只允许 POST，固定路径六条：两种核对版本保存，外出、出差、豁免及合并出勤四种方案保存。另有四条动作正则，只接受 `/outing-execution/{正整数}/actions`、`/trip-execution/{正整数}/actions`、`/exempt-execution/{正整数}/actions`、`/public-attendance/{正整数}/actions`，均带完整 `/api/v1/attendance` 前缀并作 `fullmatch`。

原通用 `_supported_target` 保持，不加入这些公出路径。只扩展请求包装使用的 `_supported_request_target`，让原夹具能够为明确目标生成本次标记；新增 `dispatch_rule_versions` 仅安装到 `rule_versions.current_login`，这是十个生产入口复用的保存保护所在模块。

专用分支只对这十路径检查活跃标记与原先明确登记的同一个身份函数，且请求不能包含 `session_id` Cookie。非公出路径转回原通用分支，其原行为保持。其他模块仍用原分支，因此即使收到完全相同的公出路径和活跃标记，也不能使用公出私有支持。

RBAC 与税务的独立分支、原通用分支、登记函数、请求标记生成与清理逻辑及所有旧名单保持。带真实 Cookie（包括空值 session_id）、未知身份、无标记、错方法、错路径和失效标记均交给真正认证；计件及 Portal 不增加私有支持。

## 旧身份与新边界

公出和豁免核对用例沿用已登记的 `sample` 闭包；执行链经 `requests_sample/completion/public/preview_sample` 准备，仍使用原明确登记的身份。已有只读、员工、越界临时身份继续不登记。本批不扫描任意 override、不增建 User、不修改业务 lambda 或断言。

新增 `test_trusted_public_named_versions.py` 共十项参数化边界，每项检查：

- 精确方法与路径、正整数编号，无标记、错标记、过期标记和附尾路径。
- 公出十路径间不能互借当前标记。
- 公出标记不能用于其他模块，也不能用于其他模块自己的路径；考勤、税务、RBAC、排班的活跃标记也不能转用于公出路径。
- 已登记身份被替换或移除后不得放行。
- 空值或其他 session_id Cookie 确实委托核心认证；这个探针不模拟认证成功，不当作真实 Cookie 验收。

静态记录确认旧所有常量、`_supported_target`、`_rbac_management_target`、登记函数、原通用/RBAC/税务分支、`request/close` 语法树不变；安装函数只新增公出专用分支，并将 rule_versions 原别名指向该分支。原 20 项真实基线、旧边界及基础夹具逐字节保持。

完整方法、路径和指纹见 `public-legacy-adapter-static-20261201.json`。当前十项只完成静态准备，实际结果为 `unknown`；原失败、修复后真实检查、这些旧模拟边界和最终完整结果分别保存，不拼作全系统验收。原 47 项及 `H2-04 PARTIAL` 保持。
