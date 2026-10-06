#!/usr/bin/env bash
# 在服务器容器内执行测试（项目要求：测试在测试环境完成验证，不在本地跑）
set -euo pipefail

DEPLOY_DIR="${DEPLOY_DIR:-/opt/hrms}"
export HRMS_ROOT="$DEPLOY_DIR"
COMPOSE="docker compose -f infra/docker-compose.yml --env-file .env"

cd "$DEPLOY_DIR"

log() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }

log "单元测试（纯函数，不需要数据库；少量端点级用例须连 hrms_hrnet 访问 DB）"
# 测试代码通过 bind mount 挂载，避免打进生产镜像
docker run --rm \
  --env-file .env \
  --network hrms_hrnet \
  -v "$DEPLOY_DIR/apps/api/tests:/app/tests:ro" \
  --entrypoint pytest \
  hrms-api:latest \
  /app/tests -q -p no:cacheprovider

log "薪资折算基准实测（用户确认口径）"
docker run --rm --env-file .env \
  --entrypoint python hrms-api:latest -c "
from decimal import Decimal
from app.services.payroll_basis import (
    STANDARD_WORKDAYS, MONTHLY_SALARY_DAYS, OVERTIME_MULTIPLIERS,
    daily_rate, hourly_rate, daily_rate_for_annual,
)
assert STANDARD_WORKDAYS == Decimal('21.75'), STANDARD_WORKDAYS
assert MONTHLY_SALARY_DAYS == Decimal('21.75')
assert [str(OVERTIME_MULTIPLIERS[k]) for k in ('workday','restday','holiday')] == ['1.5','2','3']
assert daily_rate(Decimal('21750')) == Decimal('1000.00')
assert hourly_rate(Decimal('21750')) == Decimal('125.00')
a = daily_rate_for_annual(Decimal('240000'), Decimal('0.5'))
b = daily_rate_for_annual(Decimal('360000'), Decimal('0.5'))
assert a != b, '年薪逐人不同却算出相同结果'
print(f'  月工作日 {STANDARD_WORKDAYS} | 日薪 {daily_rate(Decimal("21750"))} | 时薪 {hourly_rate(Decimal("21750"))}')
print(f'  年薪 24万 -> 日薪 {a} ；36万 -> 日薪 {b} （逐人不同 ✅）')
print('  全部口径校验通过')
"

log "测试完成"
