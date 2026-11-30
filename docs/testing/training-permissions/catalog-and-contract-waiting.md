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

## 2026-12-01 原版本基线已确认，三条修复候选待重验

主任务已在服务器 `parallel-catalog-contract-baseline-20261201-r1` 完成上述6项原版本检查。收集任务57192退出0，但实际业务检查退出1：开发设置3项正常等待通过、3项等待时收权未达到要求，生产设置未执行。原受测镜像和595份来源前后不变，没有准备错误。

课程、计划、合同的正常等待对照均返回200，只改变指定内容；三个收权反例也返回200，且去敏记录中的 `original_records_unchanged=false`。要求是返回401并保留原资料，因此属于已复现的等待后仍写入问题。公开记录仅含操作类型、状态和原记录是否保持，见主任务收取的 `failure-proofs.json`，没有打印业务内容。

本次候选只修这三个实际入口：课程及计划先取得各自记录，再统一复核当前登录；合同修改先核对原人员范围、取得员工及合同记录，等待结束后复核当前登录，再按当前人员关系重查合同范围。全部复核都使用真实登录检查，没有空登录版本放行分支。合同其他参数、处理规则以及薪资档案逻辑未改，首批代报名/成绩修复保持叠加。

旧人员范围测试中，只有允许的合同维护对照需要显式覆盖HR模块的登录复核依赖；该测试仍只证明部门范围，不能代替真实登录证据。真实6项和原13项文件均不改、不覆盖认证。

建议服务器将新6项与原13项、旧培训范围、人员范围、角色显示及登录安全检查一起回归。主任务另已回报首批联合候选两设置各113通过，但只属于首批版本，不能替代本次新三入口修复验证。当前本次修复尚未服务器通过，也未做本批Safari或正式发布；其他培训维护及社保参保结束等未覆盖场景继续保留。
