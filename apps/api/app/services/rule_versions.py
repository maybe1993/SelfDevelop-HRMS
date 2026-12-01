"""规则范围、区间与不可变快照；当前仅核对加班规则，不接计算消费者。"""
import hashlib
import json
from datetime import date
from decimal import Decimal
from sqlalchemy import select, text
from app.services.overtime_engine import validate_pay_mode
from app.models.attendance import OvertimeRule
from app.models.rule_version import AttendanceRuleVersion
from app.models.system import Department, Employee, Position

RANK = {'employee': 3, 'position': 2, 'department': 1}
MESSAGE = '核对本次选用依据；只有另行确认为用于重算的首批版本才参与之后的主动重算，其他版本仍仅核对。'


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def snapshot(row):
    result = {}
    for c in OvertimeRule.__table__.columns:
        if c.name in ('created_at', 'updated_at'): continue
        v = getattr(row, c.name)
        result[c.name] = str(v) if isinstance(v, Decimal) else v.isoformat() if isinstance(v, date) else v
    return result


async def reviewed_source(db, row):
    value = snapshot(row)
    if value.get('pay_mode') == 'compensatory':
        from app.services.comp_credit import active_type
        kind = await active_type(db)
        if kind is None or kind.ot_type_scope not in (None, 'all', value['rule_type']):
            raise ValueError('请先启用唯一的调休假别，并核对允许转调休的加班类型。')
        value['comp_leave_type_id'] = kind.id
    return value


def scope(value):
    kind = value.get('scope_type')
    if kind not in RANK: raise ValueError('适用范围类型无法确认，请先核对规则')
    ids = value.get('scope_values')
    if isinstance(ids, str):
        try: ids = json.loads(ids)
        except ValueError: raise ValueError('适用范围资料损坏，请先核对规则') from None
    if not isinstance(ids, list) or not ids:
        raise ValueError('适用范围未选择，不能当作全公司；请明确选择人员、职位或部门')
    if any(type(i) is not int or i < 1 for i in ids) or len(set(ids)) != len(ids):
        raise ValueError('适用范围须为不重复的有效编号，请先核对规则')
    if value.get('rule_type') not in ('workday', 'restday', 'holiday'):
        raise ValueError('加班场景无法确认，请先核对规则')
    return kind, set(ids)


async def validate_references(db, value):
    kind, ids = scope(value)
    model = {'employee': Employee, 'position': Position, 'department': Department}[kind]
    found = set((await db.execute(select(model.id).where(model.id.in_(ids), model.status == 'active'))).scalars())
    if ids != found: raise ValueError('适用范围包含不存在或已停用的资料，请先核对规则')


def overlaps(a, b):
    return a.effective_from <= b.effective_to and b.effective_from <= a.effective_to


def validate_version(row):
    if row.effective_to < row.effective_from or digest(row.snapshot) != row.digest:
        raise ValueError('规则版本资料无法核对，请联系管理员，不能自动选择其他规则')
    scope(row.snapshot)


def select_version(rows, *, employee_id, department_id, position_id, work_date, rule_type):
    if rule_type not in ('workday', 'restday', 'holiday'): raise ValueError('请选择有效的加班场景')
    candidates = []
    for row in rows:
        validate_version(row)
        if not row.effective_from <= work_date <= row.effective_to or row.snapshot['rule_type'] != rule_type: continue
        kind, ids = scope(row.snapshot)
        value = {'employee': employee_id, 'department': department_id, 'position': position_id}[kind]
        if value in ids: candidates.append(row)
    # 任一同级冲突都应先整改，即使当前有更高优先级也不隐藏。
    for rank in RANK.values():
        if sum(RANK[r.snapshot['scope_type']] == rank for r in candidates) > 1:
            raise ValueError('同一天命中同级的多个规则版本，请先处理冲突，不能自动挑一条')
    return max(candidates, key=lambda r: RANK[r.snapshot['scope_type']], default=None)


async def save_version(db, *, source_id, expected_digest, start, end, user_id):
    if end < start: raise ValueError('结束日期不能早于开始日期')
    # 同一事务串行核对范围、版本号和写入，防止并发各自通过。
    await db.execute(text('SELECT pg_advisory_xact_lock(20261101, 24)'))
    source = (await db.execute(select(OvertimeRule).where(OvertimeRule.id == source_id).with_for_update().execution_options(populate_existing=True))).scalar_one_or_none()
    if source is None: raise ValueError('规则不存在或无权处理')
    value = await reviewed_source(db, source)
    if digest(value) != expected_digest: raise ValueError('规则已变化，请刷新后重新核对')
    validate_pay_mode(value.get('pay_mode'))
    if source.status != 'active': raise ValueError('请先核对并启用原规则，再保存核对版本')
    await validate_references(db, value)
    planned = value.get('effective_date')
    if planned and start < date.fromisoformat(planned): raise ValueError('版本开始日期不能早于原规则的计划生效日')
    rows = (await db.execute(select(AttendanceRuleVersion))).scalars().all()
    kind, ids = scope(value)
    version = 1
    for old in rows:
        validate_version(old)
        if old.source_id == source_id: version = max(version, old.version + 1)
        if not (start <= old.effective_to and old.effective_from <= end): continue
        if old.source_id == source_id: raise ValueError('这条规则已有重叠日期的版本，请选择不重叠的日期')
        old_kind, old_ids = scope(old.snapshot)
        if old.snapshot['rule_type'] == value['rule_type'] and old_kind == kind and ids & old_ids:
            raise ValueError('同级规则的适用范围和日期重叠，请先调整，不能保存核对版本')
    row = AttendanceRuleVersion(source_id=source_id, version=version, effective_from=start, effective_to=end,
                                snapshot=value, digest=digest(value), created_by=user_id)
    db.add(row)
    await db.flush()
    return row
