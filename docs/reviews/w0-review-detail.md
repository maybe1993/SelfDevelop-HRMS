# W0 工程基座 — 评审明细

> **状态**：🔶 待评审
> **日期**：2026-10-05
> **配套**：`docs/reviews/w0-delivery.md`

每项含：检查细节 / 评审方法（可复制命令 + 预期输出）/ 判定标准（阻断 / 一般 / 建议）。

---

## 一、配置安全性

### R-01 敏感配置无默认值（阻断级）
**细节**：`SECRET_KEY`、`CSRF_SECRET`、`DATABASE_URL`、`REDIS_URL` 缺省时必须启动失败，不得有兜底默认值。

**方法**：
```bash
docker compose -f infra/docker-compose.yml --env-file .env run --rm api \
  python -c "from app.core.config import Settings; Settings()"
# 移除 SECRET_KEY 后应抛 ValidationError
```
**判定**：任一项缺省未报错 → **阻断**

### R-02 密钥长度校验（阻断级）
**细节**：`SECRET_KEY`/`CSRF_SECRET` 长度 < 32 必须拒绝。

**方法**：
```bash
docker compose -f infra/docker-compose.yml --env-file .env run --rm api \
  python -c "
from app.core.config import Settings
import os
try:
    Settings(SECRET_KEY='short'); print('FAIL: 弱密钥被接受')
except Exception: print('PASS: 弱密钥被拒绝')"
```
**判定**：接受弱密钥 → **阻断**

### R-03 模块导入不触发配置校验（一般）
**细节**：`get_settings()` 必须惰性，否则本地静态检查（无环境变量）会 ImportError。

**方法**：
```bash
docker compose -f infra/docker-compose.yml --env-file .env run --rm api \
  python -c "import app.main; print('PASS: 导入成功')"
```
**判定**：导入即报错 → 一般

---

## 二、日志脱敏（阻断级）

### R-04 敏感键完全掩码
**细节**：`password/token/api_key/bank_account/salary/amount/id_card` → `***`

**方法**（服务器执行）：
```bash
docker compose -f infra/docker-compose.yml --env-file .env run --rm api \
  pytest tests/test_logging_redaction.py -v
```
**预期**：全部 passed
**判定**：任一敏感键未掩码 → **阻断**

### R-05 证件号不可还原
**细节**：日志中不得出现完整 18 位证件号。

**方法**：
```bash
docker compose -f infra/docker-compose.yml --env-file .env run --rm api \
  python -c "
from app.core.logging import redact
v = redact({'id_card':'310101199001011234'})['id_card']
assert '31010119900101' not in v, v
print('PASS:', v)"
```
**判定**：可还原 → **阻断**

---

## 三、薪资口径正确性（阻断级）

### R-06 折算基准
**细节**：月工作日 **21.71**、月计薪天数 21.75、日工时 8、加班 1.5/2/3。

**方法**：
```bash
docker compose -f infra/docker-compose.yml --env-file .env run --rm api \
  pytest tests/test_payroll_basis.py -v
```
**判定**：任一口径不符 → **阻断**（业务错误会直接算错工资）

### R-07 年薪逐人可配（阻断级）
**细节**：不同年薪须得出不同折算额，证明非统一方案金额。

**方法**：
```bash
docker compose -f infra/docker-compose.yml --env-file .env run --rm api \
  python -c "
from decimal import Decimal
from app.services.payroll_basis import daily_rate_for_annual as f
a=f(Decimal('240000'),Decimal('0.5')); b=f(Decimal('360000'),Decimal('0.5'))
assert a!=b, '两人年薪不同却算出相同日薪'
print(f'PASS: 24万->{a}  36万->{b}')"
```
**判定**：结果相同 → **阻断**

### R-08 金额精度（阻断级）
**细节**：金额必须 2 位小数，禁止 float。

**方法**：
```bash
docker compose -f infra/docker-compose.yml --env-file .env run --rm api \
  python -c "
from decimal import Decimal
from app.services.payroll_basis import daily_rate
r=daily_rate(Decimal('20000')); assert r.as_tuple().exponent==-2, r
print('PASS:', r)"
```
**判定**：精度非 2 位 → **阻断**

---

## 四、CSRF / Origin 校验（阻断级）

### R-09 禁止前缀匹配绕过
**细节**：`https://app.example.com.evil.com` **不得**被判为合法来源。

**方法**：
```bash
# 容器内以不同 Origin 发起写请求，均应 403
curl -s -o /dev/null -w '%{http_code}\n' -X POST \
  -H 'Origin: https://app.example.com.evil.com' \
  http://localhost:8080/api/anything
```
**预期**：403
**判定**：返回非 403 → **阻断**

### R-10 畸形 URL 拒绝
**细节**：`Origin: not a url`、`Origin: //evil.com` 必须拒绝（fail-closed）。

**方法**：
```bash
for o in "notaurl" "//evil.com" "ht!tp://x" "http://"; do
  code=$(curl -s -o /dev/null -w '%{http_code}' -X POST -H "Origin: $o" http://localhost:8080/api/x)
  echo "$o -> $code"; done
```
**判定**：任一非 403 → **阻断**

### R-11 安全方法豁免
**细节**：GET/HEAD/OPTIONS 不应触发 CSRF 校验。

**方法**：`curl -s -o /dev/null -w '%{http_code}' http://localhost:8080/healthz` → 预期 200

---

## 五、容器与部署（阻断级）

### R-12 镜像构建成功
```bash
docker images | grep hrms-api
```
**判定**：无镜像 → **阻断**

### R-13 健康检查
```bash
curl -fsS http://localhost:8080/healthz     # 200 {"status":"ok"}
curl -fsS http://localhost:8080/readyz      # 200 且 checks 全 ok
```
**判定**：任一失败 → **阻断**

### R-14 非 root 运行
```bash
docker compose -f infra/docker-compose.yml exec api id -u   # 应为非 0
```
**判定**：返回 0 → **阻断**

### R-15 数据库/Redis 未暴露宿主端口
```bash
ss -tln | grep -E ':(5432|6379)' # 不应出现由本栈监听的条目
```
**判定**：公网/宿主可见 → **阻断**

### R-16 资源限额生效
```bash
docker inspect hrms-api-1 --format '{{.HostConfig.Memory}} {{.HostConfig.NanoCpus}}'
```
**预期**：内存 2147483648(2G)，CPU 1500000000(1.5)

### R-17 端口避让（不与既有业务冲突）
```bash
ss -tln | grep -E ':(80|43000)\s'   # 均为既有服务，本栈不应占用
docker compose -f infra/docker-compose.yml ps  # nginx 仅映射 8080
```

### R-18 迁移可执行
```bash
docker compose -f infra/docker-compose.yml run --rm api alembic upgrade head
docker compose -f infra/docker-compose.yml exec -T postgres \
  psql -U hrms_app -d hrms -c '\dt'   # 应含 department/app_user/audit_log/import_batch
```

---

## 六、既有业务不受影响（阻断级）

### R-19 new-api 存活
```bash
docker ps --filter name=new-api --format '{{.Names}} {{.Status}}'
```
**判定**：非 Up → **阻断**

### R-20 资源占用留有余量
```bash
free -m; df -h /
```
**判定**：内存 >85% 或磁盘 >80% → **阻断**（共享 CPU 实例）

---

## 七、凭据安全（阻断级）

### R-21 仓库无凭据
```bash
git ls-files | grep -E '\.env$|local-secrets|\.sql$|\.csv$|\.xlsx$'
```
**预期**：无输出

### R-22 镜像不含凭据
```bash
docker run --rm hrms-api:latest ls -la /app | grep -E '\.env$'
docker run --rm hrms-api:latest printenv | grep -iE 'password|secret'
```
**判定**：发现凭据 → **阻断**

### R-23 服务器 .env 权限
```bash
stat -c '%a %n' /opt/hrms/.env    # 预期 600
```

---

## 八、测试执行位置（一般）

### R-24 测试必须在服务器跑
**细节**：本地不启服务、不装 Docker、不建库。

**方法**：
```bash
docker ps -a --format '{{.Names}}' | grep -E 'postgres|redis|hrms'   # 本地应无
```
**判定**：本地存在服务 → **一般**

---

## 判定汇总

| 级别 | 项数 | 项 |
|---|---|---|
| 阻断 | 17 | R-01,02,04,05,06,07,08,09,10,12,13,14,15,19,20,21,22 |
| 一般 | 3 | R-03,16,24 |
| 建议 | 1 | R-11 |

> **当前 R-12/R-13/R-18 尚未验证**（构建仍在进行），在通过前本单元不得判定为完成。