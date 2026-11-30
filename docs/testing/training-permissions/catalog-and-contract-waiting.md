# 课程、计划及合同维护的等待收权检查准备

## 本批范围

首批代报名和成绩维护修复已由主任务统一安排服务器重验，本批不重复启动。原13项文件保持原样。

本批新增两份独立真实登录检查文件，生产应用没有改动，也没有在本机执行测试、构建或服务：

- `test_training_catalog_waiting_access.py`：课程名称和计划标题的更新，各有一个正常等待对照和一个等待时收回培训维护权限的反例，共4项。
- `test_contract_waiting_access.py`：合同备注更新，正常等待对照和等待时收回员工维护权限，共2项。

每项由另一独立事务锁住实际业务记录。检查必须观察请求被该事务阻塞，随后才修改角色；没有真实等待就不能记作并发证据。正常对照预期200，只允许指定内容与更新时间变化；收权反例预期401，原业务记录、相邻资料和时间戳均保留。账号使用服务器隔离库的新合成账号，不覆盖真实账号的口令或角色。

## 完整依赖和服务器节点

新增文件使用已有 `test_hs02_sessions.accounts`、`test_training_write_access.training_writer`、`test_training_write_access.wait_for_holder` 及 `rbac_client.patch_role`。其中合同测试只复用合成员工和真实登录，不使用工资夹具，也不依赖工资资料。

服务器节点：

- `test_training_catalog_waiting_access.py::test_training_catalog_update_waiting_permission_change[none-course]`
- `test_training_catalog_waiting_access.py::test_training_catalog_update_waiting_permission_change[permission-course]`
- `test_training_catalog_waiting_access.py::test_training_catalog_update_waiting_permission_change[none-plan]`
- `test_training_catalog_waiting_access.py::test_training_catalog_update_waiting_permission_change[permission-plan]`
- `test_contract_waiting_access.py::test_contract_update_waiting_permission_change[none]`
- `test_contract_waiting_access.py::test_contract_update_waiting_permission_change[permission]`

原13项文件SHA-256仍为 `2e0901214094a822043e755f7a04a0599dd6a1af13512c0f71432bb4c1278b21`。

## 静态线索和实际结论分开

当前课程修改、计划修改、合同修改及参保结束路径都先检查维护权限，随后读取资料、修改和提交；静态阅读未见等待结束后再次核对当前登录，也未见对应的真实等待专项。参保结束目前仅记录为后续待核对入口，本批没有新增其反例，也没有修改社保代码。

这只是选定反例的依据，不能据此认定这些入口已经复现越权。当前状态为 `PREPARED_NOT_RUN`；实际结果须由服务器执行后记录，不能借用首批代报名和成绩维护的结果。也不能把6项专项代替全部合同、培训或系统权限验收。
