"""配置关联人员的完整可见性：不裁剪部分字段，避免保存时覆盖隐藏人员。"""
import json
from sqlalchemy import select
from app.api.deps import NotFound
from app.models.system import User
from app.services.employee_access import employee_access

MESSAGE = '配置不存在或无权处理'

def _ids(value):
    if isinstance(value, str):
        value = json.loads(value)
    if value is None:
        return set()
    if not isinstance(value, list) or any(type(v) is not int or v < 1 for v in value):
        raise ValueError('关联人员格式有误')
    return set(value)

def _refs(row):
    people = _ids(getattr(row, 'exclude_employee_ids', None))
    users, departments = set(), set()
    positions = _ids(getattr(row, 'position_ids', None))
    scope = getattr(row, 'scope_type', None)
    values = _ids(getattr(row, 'scope_values', None))
    company_only = scope is not None and (scope not in ('employee', 'department', 'position') or not values)
    if scope == 'employee':
        people |= values
    elif scope == 'department':
        departments |= values
    elif scope == 'position':
        positions |= values
    uid = getattr(row, 'specialist_user_id', None)
    if uid is not None:
        if type(uid) is not int or uid < 1:
            raise ValueError('关联账号格式有误')
        users.add(uid)
    kind = getattr(row, 'target_type', None)
    if kind == 'employee':
        people |= _ids([row.target_id])
    elif kind == 'department':
        departments |= _ids([row.target_id])
    return people, users, departments, positions, company_only

async def visible_settings(db, principal, rows):
    """全公司范围保留原完整结果；受限范围必须能核清整条配置的人员。"""
    access = await employee_access(db, principal)
    if access.unrestricted:
        return rows
    refs = []
    for row in rows:
        try:
            refs.append(_refs(row))
        except (ValueError, TypeError, json.JSONDecodeError):
            refs.append(None)
    from app.models.system import Employee
    requested = set().union(*(r[0] for r in refs if r is not None))
    allowed = set((await db.execute(select(Employee.id).where(Employee.id.in_(requested), access.predicate()))).scalars()) if requested else set()
    user_ids = set().union(*(r[1] for r in refs if r is not None))
    users = set((await db.execute(select(User.id).where(User.id.in_(user_ids), User.employee_id.in_(access.employee_ids())))).scalars()) if user_ids else set()
    from app.models.system import Position
    position_ids = set().union(*(r[3] for r in refs if r is not None))
    positions = set((await db.scalars(select(Position.id).where(
        Position.id.in_(position_ids), Position.department_id.in_(access.departments)))).all()) if position_ids else set()
    return [row for row, r in zip(rows, refs) if r is not None and not r[4]
            and r[0] <= allowed and r[1] <= users and r[2] <= access.departments and r[3] <= positions]

async def require_settings_access(db, principal, row):
    if not await visible_settings(db, principal, [row]):
        raise NotFound(MESSAGE)

async def validate_settings_people(db, principal, payload):
    """写入前核对所有人员及账号，未知与越界使用相同提示。"""
    access = await employee_access(db, principal)
    try:
        people, users, departments, positions, company_only = _refs(payload)
    except (ValueError, TypeError, json.JSONDecodeError):
        raise NotFound(MESSAGE)
    if company_only and not access.unrestricted:
        raise NotFound(MESSAGE)
    await access.require_ids(db, people, MESSAGE)
    if users:
        q = select(User.id).where(User.id.in_(users), User.status == 'active')
        if not access.unrestricted:
            q = q.where(User.employee_id.in_(access.employee_ids()))
        if set((await db.execute(q)).scalars()) != users:
            raise NotFound(MESSAGE)
    for dept in departments:
        await access.require_department(db, dept)
    if positions:
        from app.models.system import Position
        query = select(Position.id).where(Position.id.in_(positions))
        if not access.unrestricted:
            query = query.where(Position.department_id.in_(access.departments))
        if set((await db.scalars(query)).all()) != positions:
            raise NotFound(MESSAGE)
