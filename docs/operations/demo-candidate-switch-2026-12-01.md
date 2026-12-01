# 独立实操候选切换与回退（只准备，未执行）

本批只交脚本供主负责人审阅。没有启动服务、备份、升级副本或切换入口；本地只核对语法树和差异，不执行脚本或测试。脚本为 `infra/scripts/demo-candidate-switch.py`，复用同目录现有 `verify-backup-restore.py` 的只读快照、约束文字核对及快照退出机制。

## R2准备阶段说明

R2明确只允许 `prepare`，`activate` 暂时阻断，等待新代理副本的衔接审阅；下文的旧网络别名切换步骤仅保留原方案记录，不可按R2执行。主负责人服务器实测回环18091首页和就绪均200，直接172.24.6.73入口对服务器本机均为预期403，属于原来源限制。R2保留并核对该限制，绝不要求放行。本次Safari公开地址是 `http://47.103.70.98:18091/`，其Mac可达性由主负责人单独核对，服务器的403不能当成外部浏览器失败。

## 本次明确的环境和候选

只处理 `mk-select-demo-api/web/pg/redis`、`mk-select-demo-net` 和两个原代理。原实操库须为 `0055_annual_balance_events`，仅新副本升级到 `0062_personnel_approval_effects`。不操作正式8080，不修改 `.env` 或代理配置，不运行compose，不拉取或构建镜像，不增对外端口。

主负责人已实际核对：`mk-select-demo-direct` 保持 `172.24.6.73:18091→80`，`mk-select-demo-proxy` 保持 `127.0.0.1:18091→80`。服务器回环检查200，直接入口检查原有预期403；不改变访问控制。运行时仍重新核对绑定、容器归属、上游及当前配置；若不符立即停止，不按历史记录猜测。

本次拟用 R52 API `parallel-payroll-check-272e80f-20261201-r52`、R53网页 `parallel-payroll-web-20d2447-20261201-r53`。仓库公开记录已确认：

- R52镜像 `sha256:00f159de77c6d74c0e9c35ae2464fc76efd9e2ae67919a330bd93c7b7f50f25a`，两设置各44项专项。
- R53已测构建 `sha256:0db703f4249df9ba4d7dd34272e987d9f33bb12117f047233e002fafa6ac0770`；运行镜像 `sha256:de3fc0fe3872c29f4e203cc91a3ed94f69a77a1a5fe1e8b61a4184f2b0860764`，四文件42项、五份产物一致。

这些是各自专项，不是最终完整或Safari验收。另已通过的0062恢复副本报告 `/opt/hrms-release-backups/parallel-fresh-demo-upgrade-0062-20261201/verification.json` 作为已有证据；本脚本仍重新备份当前实操库并重建本次副本，不能拿旧备份替代。

## 三个步骤

1. `prepare`：校验输入和实际镜像，导出本次0055一致性新备份；恢复到本次专属持久化卷，核对全部原字段、记录、约束、索引和库属性。只升级副本，检查13张新表为空、旧培训仍无需审批、原年度工资签名可核对。启动独立Redis、候选后台和网页，不对外开放端口。后台与缓存均使用副本配置，原签名密钥保留；新连接口令不写入命令或公开报告。原容器和原库继续使用。只有全部完成才记 `READY_FOR_REVIEW`。
2. `activate`：重新核对输入、原库和候选就绪，再短暂停止原API/Web；用独立只读容器再次核对原库，避免停止后仍依赖在旧API里执行命令。原API/Web只改为留存名并脱开原入口网络，绝不删除。候选接回原 `api/web` 别名，原代理核对配置后重载，两处18091就绪、首页均须与已测产物相同，才记 `ACTIVE`。
3. `rollback`：停止候选API/Web，解除其入口别名，恢复留存原容器名和原别名，启动原容器并核对两处18091；随后停止候选副本和缓存。原库始终未被升级或恢复，不进行数据库降级。候选卷与候选新记录保留，不自动合并进原库。若原库在准备期间出现正常新记录，回退保留它们；结构或版本不符则标明失败交主负责人核对，不能覆盖。

`activate` 中途出错会自动尝试 `rollback`。进程意外中断时，用同一状态目录显式执行 `rollback`，依照保存的原容器ID恢复，不依靠可能已改名的容器名。只有本次标签和ID均匹配的资源才可清理；不会清理其他检查。准备失败不留下可用的就绪状态，切换前检查失败记 `ACTIVATE_BLOCKED`；需要重新核对和准备。

## 输入记录

服务器受保护目录下建立去敏JSON。下列路径须对应服务器实际原件，摘要须由主负责人核定后填写；占位符不能执行。不要指向口令文件、原始日志或备份。

```json
{
  "api_image": "sha256:00f159de77c6d74c0e9c35ae2464fc76efd9e2ae67919a330bd93c7b7f50f25a",
  "web_image": "sha256:de3fc0fe3872c29f4e203cc91a3ed94f69a77a1a5fe1e8b61a4184f2b0860764",
  "web_builder": "sha256:0db703f4249df9ba4d7dd34272e987d9f33bb12117f047233e002fafa6ac0770",
  "api_manifest": {"path": "/opt/hrms-release-backups/parallel-payroll-check-272e80f-20261201-r52/source-manifest.json", "sha256": "<核定的64位摘要>"},
  "web_manifest": {"path": "/opt/hrms-release-backups/parallel-payroll-web-20d2447-20261201-r53/source-manifest.json", "sha256": "<核定的64位摘要>"},
  "api_tests": {"path": "<R52服务器实际专项报告绝对路径>", "sha256": "<核定的64位摘要>", "tests_each_mode": [44, 44]},
  "web_tests": {"path": "<R53服务器实际web-tests.json绝对路径>", "sha256": "<核定的64位摘要>", "total_tests": 42}
}
```

R52/R53允许测试或文档提交编号不同，但全部应用代码、迁移、依赖声明、网页源码和Docker/Nginx输入必须逐份相同。每个运行镜像仍须匹配自己的清单标签；后台实际完整代码树、网页构建的实际完整源码树、构建及运行的全部产物都重新核对。API报告必须实际PASS、两设置均有正数且与输入44/44相同、来源前后保持、临时清理完成。网页报告必须实际PASS、42项及真实构建/运行镜像匹配、来源前后保持、全部产物匹配；不把重建产物当作已测产物。

若实际构建镜像中还有未列入清单的检查输出，或代理不是已核对的 `api/web` 上游，先说明并核对，不跳过完整清单或擅自修改配置。现有R54/R55结果另行保留，不能与44/42拼成此候选的完整通过数。

## 审阅后由主负责人在服务器执行

脚本默认拒绝执行，以下仅为审核用步骤，本文没有执行这些命令。状态目录必须是 `/opt/hrms-release-backups` 下尚不存在的新目录。执行前应暂停实操人员的新保存；如果原库在准备后变化，脚本会停止，须重新备份准备。

```bash
python3 /opt/<已审阅脚本目录>/demo-candidate-switch.py prepare \
  --state /opt/hrms-release-backups/demo-safari-0062-<唯一批次> \
  --evidence /opt/hrms-release-backups/<本次去敏输入.json> \
  --evidence-sha256 <输入JSON的核定64位摘要> \
  --source-redis mk-select-demo-redis --execute
```

看到 `READY_FOR_REVIEW` 后审阅 `verification.json` 和受保护记录，确认没有未完成事项，再执行：

```bash
python3 /opt/<已审阅脚本目录>/demo-candidate-switch.py activate \
  --state /opt/hrms-release-backups/demo-safari-0062-<唯一批次> --execute
```

需要恢复时：

```bash
python3 /opt/<已审阅脚本目录>/demo-candidate-switch.py rollback \
  --state /opt/hrms-release-backups/demo-safari-0062-<唯一批次> --execute
```

`verification.json`只记录状态、公开步骤与通俗错误原因、镜像、备份摘要和专项数量；不会输出带口令的命令、配置或原工资。`state.private.json`、`*.private.env`、`operations.private.log`、数据库指纹及新备份只留服务器0700目录、文件0600，禁止入Git或公开归档。回退后的候选数据须由主负责人另行核对，不能宣称已合并或已删除。

脚本尚未进行服务器实际演练，不能据此声称切换、回退或Safari已通过。正式验收、公司业务对账和最终同版完整仍按原待办分别完成。
