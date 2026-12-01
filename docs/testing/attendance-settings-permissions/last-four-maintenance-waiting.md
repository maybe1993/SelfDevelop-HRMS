# 最后4个新建入口：配置表维护锁等待，独立8项

本批只补 `create_punch_method`、`create_alert_rule`、`create_compliance`、`create_comprehensive_hours`，各1项正常保存、1项等待期间由管理员撤回维护权限，共8项。当前状态 `PREPARED_NOT_RUN`；没有服务器结果，不称已发现漏洞或已通过。

## 等待场景与适用边界

独立事务在固定配置表取得 `LOCK TABLE ... IN SHARE MODE`，模拟数据库维护事务暂占表。PostgreSQL 16 中普通 INSERT 需要 `RowExclusiveLock`，它与 SHARE 冲突；普通 SELECT 的 `AccessShareLock` 仍可通过，事务回滚释放锁。依据为[PostgreSQL 16 锁说明](https://www.postgresql.org/docs/16/explicit-locking.html)。这是“数据库维护事务占表时的保存等待”，不冒称平常业务来源、外键或唯一键等待。

| API函数 | 测试简称 | 固定表 |
| --- | --- | --- |
| `create_punch_method` | `create_punch` | `punch_method` |
| `create_alert_rule` | `create_alert` | `exception_alert_rule` |
| `create_compliance` | `create_compliance` | `schedule_compliance` |
| `create_comprehensive_hours` | `create_comprehensive` | `comprehensive_hours_rule` |

静态调用链中，这4个新建入口最终提交各自配置表；合规和综合工时的关联校验只读员工、部门、职位等，不需写这4表。管理员 `patch_role` 使用角色、权限、范围、用户及RBAC事务锁，没有访问这4个配置表，所以本批安排在表锁仍被持有时通过正常接口完成撤权。该判断仍由服务器真实运行核对；若撤权因额外锁顺序未能完成，测试报告准备限制，释放表锁并收齐请求，不强改登录版本或绕过认证。

## 真实证据与预期

使用已有私有夹具的真实普通账号、Cookie、管理员及合成来源。先获得 SHARE，再发正常 HTTP 保存请求；通过 `pg_blocking_pids` 及 `pg_locks` 同时确认持有事务的 ShareLock、该请求在同一表等待的 RowExclusiveLock，并在内部断言等待SQL是对应 INSERT。SQL原文、绑定值和会话资料不输出。撤权对照还会在正常管理员接口返回200后再次确认保存仍在 INSERT 等待，随后持有事务回滚释放表锁。

正常对照必须201，只新增一条完整申报记录，每个申报字段逐项核对，原8类设置及员工所有字段保持。收权反例预期原Cookie返回401，不新增配置，原快照全部保持。证明标记 `LAST_FOUR_SETTINGS_MAINTENANCE_WAIT`；等待类型固定为 `database_maintenance_table_share`，不能和原26项业务/唯一等待、53项角色及客户端保存前撤权混算。

无伪造审批、内部身份模拟、插入mock、业务hook或用sleep代替阻塞；只观察数据库锁。持有事务不插入记录、不改变DDL，最后回滚。普通新增是否成功由真实接口决定，清理沿用夹具唯一前缀/明确新ID，不能整表清空。若表锁获取、观察、管理员撤权任一步不能完成，保留实际准备失败，不据此称权限漏洞。

## 文件与服务器执行

新文件：`apps/api/tests/test_last_four_settings_maintenance_waiting_access.py`，SHA-256 `d39810ac001f1b6db7bc6f455ca7ab9c6bcedb7dfc2db457d92a4875e4f8141c`。只新增本文件和本说明，不改应用、旧测试、身份helper或数据库约束。真实业务SQL等待9入口26项和完整角色53项的原文件保持。

依赖：`tests.test_last_thirteen_settings_waiting_access` 的 `last_settings_writer`、`last_operation`、`last_request`、`last_state`、`last_normal_effect`，以及已有 `test_hs02_sessions.accounts`、`rbac_client.patch_role`、`test_training_write_access.wait_for_holder` 和公共配置。私有夹具依赖文件SHA-256：`1ea1fe6dc40899676d084f75dfec1d92561bddaa9ab3a421cff135cb08b2c7fd`；应连同新文件只读挂载，不只挂测试入口。

由主任务在隔离服务器的不可变应用来源上执行：

```text
python -m pytest /app/tests/test_last_four_settings_maintenance_waiting_access.py -q -s -p no:cacheprovider
```

节点 `test_last_four_settings_recheck_after_maintenance_table_insert_wait`，8项；要求已有PostgreSQL16隔离库、Redis、原迁移、测试数据库守卫及该测试账号取得配置表SHARE的权限。没有上述条件就如实报准备限制，不降低权限或约束。本机只做静态语法与差异检查，不运行测试、构建或服务；服务器、Safari及发布由主任务统一安排。
