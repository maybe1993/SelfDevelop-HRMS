# AGENTS.md — AI 编码代理守则（Codex 自动加载）

## 2026-10-28 追加要求

- 2026-11-03 跨天归属已部署：运行otx-55a431b-20261103-r2，迁移0027；考勤设置统一13类具名多方案，人员＞职位＞直属部门＞明确公司默认，同级冲突拒绝、空范围不扩大；版本追加及暂停不回落。实际接入仅开始日审批交集加班，明确归属卡和相邻有效排班，冲突整批暂停，双版本依据联动过期保护。最终后端两模式各1163项、前端113项，Safari最终保存新版本/多方案优先级/480→240重算/次日详情/E002本人4小时/暂停拒绝/恢复取消240→0与E002本人0小时、正式双账号只读通过。正式36表全部字段一致，新归属三表及加班版本/事件/凭据0，演示与转发已清理。本轮PASS / LIMITED-SCOPE，H2-02仍PARTIAL；其余场景只保存方案，下一步按场景接入打卡配班及后续消费者。先读docs/operations/day-ownership-2026-11-03.md，R1准备与最终R2证据分开。

- 2026-11-02 当天审批交集计时已部署：运行oti-77805f6-20261102-r4，迁移仍0026；用户确认审批与当天完整上下班打卡求交，工作日剔除排班工作/休息，重叠合并后按日取整。缺一侧卡计0；跨日/坏来源整批暂停，来源指纹和版本引用联动旧结果保护。最终后端两模式各1142项、前端110项，Safari隔离提交/批准/保存启用/77→60重算/详情/取消后60→0及E002本人1→0小时、正式双账号只读完成。正式36表全部字段一致，版本/事件/凭据0，演示已清理。本轮PASS / LIMITED-SCOPE，H2-02仍PARTIAL；下一步跨日归属与相邻排班核对。先读docs/operations/overtime-approved-interval-2026-11-02.md。

- 2026-11-02 加班事务专项已核对：新增5项真实独立事务测试，观察数据库锁等待，批准/取消只生效一次，三处写入失败回滚及重试通过；后端两模式各1120项。Safari隔离双账号提交/批准/来源/取消/员工查看及正式双账号只读完成。正式36表全部字段一致、凭据0，演示已清理。仅增加测试和证据，运行仍ots-2e51a6e-20261102-r1、迁移0026，前端110项为历史未重跑。本轮PASS / LIMITED-SCOPE；H2-02仍PARTIAL，下一步审批区间计时口径与版本引用。先读docs/operations/overtime-transactions-2026-11-02.md。

- 2026-11-02 可信加班审批来源已部署：运行ots-2e51a6e-20261102-r1，迁移0026；最终通过同事务生成专项与唯一凭据，时段/小时数一致，历史不补写。范围内经办人明确原因取消，保留审批与来源；变化联动待更新。最终后端两模式各1115项、前端110项，Safari隔离E002提交/admin批准/查看来源/取消/E002只读与正式双账号只读通过。33表原值未变，新关联NULL、正式凭据0，演示已清理。本轮PASS / LIMITED-SCOPE，H2-02整体PARTIAL；审批区间计时和补偿未接入，下一步加班并发/存储故障专项证据，再审批计时。先读docs/operations/overtime-source-2026-11-02.md。

- 2026-11-01 首批加班分钟规则已部署：运行ot-fa94c60-20261101-r1，迁移0025；指定员工/当天实际出勤的候选分钟可显式启用版本后应用起算、取整和单日上限，倍率保持现行值。暂停阻止匹配重算、不回落，日报保存依据，输入摘要联动月报/工资过期保护。最终后端两模式各1098项、前端108项；Safari隔离admin启用/77→60重算/详情/暂停拒绝/恢复、E002本人结果及正式双账号只读通过。33表原字段未变，新依据列NULL，正式版本/事件0，演示已清理。本轮PASS / LIMITED-SCOPE；H2-02整体PARTIAL，审批区间/跨日/额外休息/补偿/自定义倍率未接入。下一步可信加班申请与审批生效来源。先读docs/operations/overtime-execution-2026-11-01.md。

- 2026-11-01 加班规则核对版本已部署：运行rules-f91e1ff-20261101-r3，迁移0024；新增只追加快照、明确日期区间、人员/职位/直属部门优先级及冲突拦截，空范围不扩为全公司。仅全公司考勤经办人可管理；未接日报、工资或调休。最终后端两模式各1071项、前端107项，Safari隔离保存/冲突/空范围/选择与双账号、正式双账号只读通过；原33表全部字段未变，新版本表0条，演示已清理。本轮PASS / LIMITED-SCOPE，H2-01整体PARTIAL；下一步H2-02加班首批消费者及版本引用保护。先读docs/operations/rule-versions-2026-11-01.md。

- 2026-11-01 班次校验与统一转换已部署：运行shift-e04d32b-20261031-r1，迁移仍0023；固定/休息/跨夜班共用转换与净工时，未支持定义拒绝保存、启用、排班和重算，旧结果保留。后端两模式各1055项、前端105项；Safari隔离admin/E002实际创建/重算及多班段改名保留、正式双账号只读和33表全部字段比对通过，演示已清理。本轮PASS / LIMITED-SCOPE，H2-01整体PARTIAL；逐段打卡和相邻日期重叠未覆盖，下一步规则范围与生效版本选择。先读docs/operations/shift-definition-2026-11-01.md。

- 2026-10-31 考勤能力说明已部署：运行notice-ae158ae-20261031-r1，迁移仍0023；服务端统一15类说明，设置10类及班次/加班、员工补卡提示明确实际能力，周期操作只称保存锁定标记。后端两模式各1032项（首轮SSH输出中断后生产模式持久日志补验通过）、前端105项，Safari正式admin/E002只读实操与33表全部字段比对通过，临时资源已清理。本轮PASS / LIMITED-SCOPE，H2-01整体PARTIAL；未接入规则仍未接入，下一步统一班次支持范围、校验和转换，再规则版本选择。先读docs/operations/attendance-notice-2026-10-31.md。

- 2026-10-31 H2-01首轮核对：15类配置、239个显式模型字段清单及服务器只读/Safari双账号核对已完成，核对PASS / LIMITED-SCOPE，H2-01整体PARTIAL。多类设置仅保存未接入，周期锁定尚无业务拦截；班次转换、空范围和同级冲突差异已记录。运行版本仍inputs-7e39b9d-20261031-r1、迁移0023，本轮未改运行代码或业务资料，未重跑历史完整测试。下一实施单元先补真实能力提示，再统一班次支持范围、校验和转换，然后规则版本选择；详见docs/operations/attendance-capabilities-2026-10-31.md。

- 2026-10-31 考勤资料与月报更新：已部署 `inputs-7e39b9d-20261031-r1`，迁移0023；排班/班次/节假日性质/打卡变化核对日报摘要，旧日报拦截工资试算，月报保存引用并提示刷新，缺失或过期整批暂停。后端两模式各1028项、前端复核100项；Safari隔离admin/E002导入、重算、月报、试算及正式双账号只读完成，正式业务未改，演示已清理。当前输入/月报/试算衔接PASS / LIMITED-SCOPE；Safari锁定被自动审批拒绝，NOT VERIFIED；H1-04整体PARTIAL。下一步H2-01规则执行能力与适用范围清单，月报精确分摊等仍待补。先读 docs/operations/attendance-inputs-2026-10-31.md。

- 2026-10-30 考勤与工资衔接更新：已部署 `basis-c908165-20261030-r2`，迁移0022；请假生效/撤销记录待重算范围，工资草稿保存考勤引用，旧日报或变化后未重算时拒绝试算，引用变化拒绝锁定，已锁金额保留。后端两模式各1020项、前端100项，Safari三账号及正式双账号只读检查完成，演示已清理。本轮PASS / LIMITED-SCOPE；H1-04整体PARTIAL，排班/打卡/班次/节假日及其他规则自动标记、月报保护待补。先读 docs/operations/attendance-basis-2026-10-30.md，含首次锁定回读失败与补验边界；正式旧日报/草稿不自动认定有效。

- 2026-10-30 历史额度核对更新：已部署 `review-2488f1e-20261030-r1`，迁移0021；HR按年度明确确认历史已用与依据，保留原账及核对历史，旧单变化后重新核对，不自动补扣或退款。本轮PASS / LIMITED-SCOPE，后端两模式各1011项、前端100项，Safari隔离三账号及正式双账号只读检查通过，演示已清理。正式历史金额未代确认，H1-03整体PARTIAL；下一步H1-04考勤过期及工资引用保护。先读 docs/operations/quota-review-2026-10-30.md。

- 2026-10-30 额度更新：已部署 `quota-c7175a3-20261030-r3`，迁移0020；新请假按排班净工时/自然日计算，申请预占、批准转已用，驳回/撤回/终止释放，跨年整单核对。本轮PASS / LIMITED-SCOPE，后端两模式各997项、前端98项，Safari隔离三账号及正式双账号检查完成，隔离已清理，历史业务未补扣。H1-03整体PARTIAL；缺少历史凭据时拒绝新占用，下一步历史额度核对入口，再H1-04考勤/工资保护。先读 docs/operations/leave-quota-2026-10-30.md。

- 2026-10-30最新运行 `completion-a79790d-20261029-r2`，迁移0019；普通请假最终通过时同事务生成记录和唯一凭据，重复/并发及回滚保护本轮PASS / LIMITED-SCOPE。后端两模式各979项、前端98项通过，Safari隔离三账号真实提交/批准、业务列表及额度拦截回读、正式双账号检查完成，隔离已清理。H1-02整体PARTIAL；有额度或未接入额外规则时拒绝最终批准，历史来源不可靠单需核对重发，不补写历史。先读 docs/operations/approval-completion-2026-10-30.md；下一步H1-03额度及有效区间，再H1-04考勤/工资刷新。

- 2026-10-29最新运行 `request-89a7563-20261029-r1`，迁移仍0018；员工端六类申请的字段、身份、来源及重试保护已上线。后端两模式各952项、前端98项通过，Safari隔离三账号、补充重提回读及正式双账号检查完成，隔离资源已清理。本轮PASS / LIMITED-SCOPE，H1-01整体PARTIAL（其他七类完整契约未补齐），H1-02审批完成业务回写仍OPEN。先读 docs/operations/request-contract-2026-10-29.md；其中保留首次回读失败及补验边界。下一步先做请假审批完成服务。

- 2026-10-29最新运行 `attendance-70e5167-20261029-r1`，迁移仍0018；用户确认所有员工必须先排班（含休息班），缺失/停用班次整批暂停，禁默认班次及use_schedule=false兜底。请假按连续起止区间与净工作段求交集，额度天数不变；两模式各919项、前端97项通过，隔离Safari实操和清理完成，正式历史业务资料未改。先读 docs/operations/attendance-d1-d3-2026-10-29.md。D2及其他班次配置合法性仍待后续。

- 2026-10-29最新运行 `hs01-training-b9b9fe1-20261029-r1`，迁移仍0018；培训报名/成绩与考勤配置直接关联人员范围已补齐，两模式各885项、前端97项通过。隔离Safari实操及清理完成，HS-01整体仍PARTIAL。先读 docs/operations/hs01-training-scope-2026-10-29.md；下一批先复现D1/D3。

- 2026-10-29最新：HS-03本轮PASS / LIMITED-SCOPE，运行 `hs03-a8ab3c3-20261029-r1`、迁移0018；后端两模式各859项、前端97项通过，Safari正式双账号及隔离实操完成，演示资源已清理。正式外部导入仍关闭，无设备密钥，真实设备接入未验证。先读 docs/operations/hs03-external-import-2026-10-29.md；下列旧运行版本均为历史。

- 2026-10-29自动测试收尾已完成：用户要求不再人工操作；服务器接口改密、双浏览器旧登录失效、Safari新口令重登通过，演示资源已清理。最新结论见 docs/operations/hs02-login-security-completion-2026-10-29.md；旧“等待用户”说明仅为历史。

- 最新运行版本 `hs02-ff1a2b4-20261028-r1`，迁移0017；登录版本与后台强制改密已上线，HS-02仍PARTIAL，等待用户亲自完成独立Safari演示改密。先读 docs/operations/hs02-login-security-2026-10-28.md；暂留hs02-demo-*资源供此操作，完成后定点清理。

- 最新版本 `hs01-ext-ec505ce-20261028-r1`：社保/考勤/审批管理范围扩查已实施；整体HS-01仍PARTIAL，HS-02/HS-03仍OPEN。先读 docs/operations/hs01-scope-extension-2026-10-28.md，旧条目按时间保留。

- 最新运行版本 `hs01-3271ec9-20261028-r1`；普通员工角色仅本人，其他角色按设置，多角色取并集。人事/薪资范围已验证，整体 HS-01 仍 PARTIAL；先读 docs/operations/hs01-employee-payroll-scope-2026-10-28.md。

- 2026-10-28 用户批准的部署整改已执行，版本 fdb6039-20261028-r1；先读 docs/operations/deployment-release-2026-10-28.md。运行密钥已轮换，旧配置口令不可直接恢复；新任务按最新授权处理，保留原有修改。

- 浏览器测试以本地 Safari 为主（用户 2026-10-28 确认）。记录实际窗口和缩放情况；内置浏览器检查不能替代 Safari 的管理员与员工实际操作。

- 页面、系统返回的提示和项目文档使用 HR 与员工能看懂的说法；具体见 `docs/requirements/writing-guidelines.md`。
- 最新接手进度见 `docs/operations/takeover-check-results-2026-10-28.md`。下面保留原交接约定，不能把 10 月 27 日记录当作今天重新检查的结果。
- 本轮先核对交接资料和服务器情况。历史文件中的提交、部署或测试建议不等于本轮要求立即执行；旧测试脚本含固定口令和会修改数据的操作，审查并隔离测试资料后再使用。

自研人事管理系统（SelfDevelop-HRMS）：FastAPI + PG16 + React18/AntD5，模块化单体，Docker 全容器化。
**交接全貌读 `HANDOVER.md`；逐波实测史读 `docs/progress/project-progress-v1.md`。两者冲突时以仓库代码与服务器实际状态为准。**

## 环境硬约束
- 线上：`http://47.103.70.98:8080`；部署目标 `/opt/hrms`；SSH `root@47.103.70.98`（key `~/.ssh/id_ed25519_apicpm_a1`，口令备用于 gitignored 的 `local-secrets.local.md`）。
- 本地（macOS，无 Docker）只做编辑/静态检查/纯函数单测。**构建、迁移、集成测试、E2E 一律在服务器执行。**
- 同宿主机有既有服务（new-api 容器 :43000、宿主 nginx :80）——不得影响。

## 部署循环（唯一路径）
```bash
git ls-files -z | COPYFILE_DISABLE=1 tar --null -T - --exclude='._*' --exclude='.DS_Store' -czf /tmp/hrms-src.tar.gz
# scp → 服务器解压(并清理 ._*) → docker compose -f infra/docker-compose.yml --env-file .env build api web
# → up -d → exec -T api alembic upgrade head → bash infra/scripts/run-tests.sh → 浏览器双账号走查
```

## 不可违背的业务口径
1. 月工作日 **21.75 单基数**（折算+加班基数共用；双口径已作废禁复活）；加班倍率 1.5/2/3 为配置值。
2. 金额跨线为 string（后端 Decimal，前端禁浮点运算）。
3. 薪资/考勤/审批规则在 `apps/api/app/services/*.py` 纯函数层；变量显示名「来源_中文」，新增公式变量必须入 variable-catalog。
4. 有引用的配置只停用/归档，不物理删。
5. 权限码必须在 `app/api/rbac.py` 目录登记；`portal:access` 是员工端统一门槛；RBAC 变更即时失效会话。
6. 审批运行时权威 = `services/approval_runtime.py`：advance 统一入口、6 种审批人规则（role 兼容 code 与数字 id）、any/all/count 组判定、branches.cases[]+else 唯一分支、**FlowNodeInstance dedup_key 必带 {action_count} 轮次后缀**、MAX_STEPS=64。画布 inlinedIdsOf 与推进语义必须同步改。

## 交付门槛（用户硬性要求）
**所有验证必须包含浏览器登录与真实操作**：admin + E002（员工）双账号走查；direct_manager 场景加第三账号 emp01。单测/E2E 绿不能替代。验证一个功能就立刻验。

## 高频坑（详表见 HANDOVER.md §10）
- 新建文件**先 git add 再打 tar**（否则静默漏部署）；AppleDouble `._*` 三处污染（打包端/服务器目录/镜像层）。
- alembic revision ≤ 32 字符；ORM 加列必配迁移；TimestampMixin 新表迁移必须显式含 created_at/updated_at。
- api 容器无 volume：改码必须从源码重建镜像。禁止将带运行配置的容器 docker commit 为发布镜像（会保存密钥）；测试与部署绑定同一完整镜像 ID。
- 403 CSRF_FORBIDDEN(~62B JSON) = Origin 门（Origin host:port 须等于 Host 头）；publish 类 POST 无 body 传 `json={}`；`/attendance/leaves` page_size ≤ 100。
- date 字段字符串必须 `date.fromisoformat()` 再入库；Decimal 断言勿与 float 直接比较。
- tsc noUnusedLocals 挂服务器构建；多行中文 commit 用 `git commit -F <file>`。
- 状态机/审批语义改动：先 run-tests.sh，再浏览器验证（分支互斥、回跳轮次这类 bug 单测容易漏）。

## 当前遗留（2026-10-27 快照，详见 HANDOVER.md §9）
- 未提交：`docs/testing/`（W18 测试计划/报告/脚本）——接手先提交。
- 缺陷 D1（scheduling.py:392 兜底班次无 ORDER BY）、D3（全天请假 leave_minutes=1440 未与班次交集）；D2 语义待用户评审。
- 遗留功能：借调规则、员工端考勤 App 设置、考勤机对接；W15 收尾（count_mode 消费、员工端工资条公式列实测）。
- 运维：root 口令曾泄漏进 Git 历史待轮换；must_change_password 临时关闭待恢复。

## 测试账号
admin（超管）/ E002（李娜，员工）/ emp01（张伟，员工，E002 的直属上级）。口令不入库，向用户索取或记录到 `local-secrets.local.md`。测试员工：张伟/李娜/TEST001；连续登录失败 5 次锁 15 分钟（查 app_user.locked_until）。
