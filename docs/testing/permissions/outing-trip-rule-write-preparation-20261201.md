# 外出与出差等待用例的旧调用准备修正

基座 `385fbcd79240901c1481b11a10370c4431c95512`，状态 `PREPARED_NOT_RUN`。本批只修测试准备，没有修改应用校验、共用认证、已有业务夹具或共享项目文档，没有执行本地测试、服务器操作或 Safari。

静态核对确认，两处 `rule_write` 仍按旧接口直接调用 `update_outing_rule(rule_id, payload, db, principal)`。当前函数需要 `rule_id, payload, request, db, principal` 五个参数；旧调用缺少真实请求，并手工构造了超级管理员身份。因此不能把这两处旧准备的失败当作公出算法、事务保护或生产权限校验失败。本批没有在本地执行来制造或改写失败证据。

修正涉及：

- `test_outing_punch_overlap.py::test_real_overlap_transaction_wait`
- `test_trip_execution.py::test_real_cross_kind_or_rule_write_lock_wait`
- 新增私有准备文件 `tests/outing_rule_write_client.py`。

`rule_write` 现在使用已有 `accounts` 真实账号夹具，由正常管理员配置一位普通HR：具有 `attendance:read`、`attendance:write` 及全公司范围，然后正常登录取得Cookie和CSRF凭据。保存通过实际 `PUT /api/v1/attendance/settings/outing-rules/{rule_id}`，没有伪造身份、请求标记或绕过校验。准备还通过正常 `/auth/me` 确认是指定普通账号、不是超级管理员。

数据库等待观察也随之改为实际PUT请求使用的同一个 `DbSession` 连接号。不能拿HTTP请求外围另开的空事务连接号观察等待。观察只包装测试数据库连接提供方式，不替换 `get_current_principal`、`current_login` 或其他生产检查；观察覆盖在账号夹具恢复前撤销，不遗留会话工厂。

原业务来源、先后事务顺序、等待断言、启停事件数量、规则最终60分钟及出差来源变化后的错误断言均保留。静态AST核对确认：两目标函数原各5条断言全部保留；另外13个和18个顶层函数内容分别保持。只新增实际HTTP保存应返回200的检查。完整文件指纹和静态核对记录见同名JSON。

这两个原测试各有3个场景，服务器复验应先精确运行两个 `rule_write`，随后保留各自另外2个事务场景一起检查，再回到相同候选完整检查。当前只有静态准备完成，没有新通过数、退出状态或运行结论；原R18记录及原版本完整检查不得改写成已通过。
