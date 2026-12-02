"""组织架构与员工 API。

- 部门 CRUD（含成环校验 INV-001）
- 员工列表/详情（受数据权限约束 INV-041）
- 字段级脱敏（INV-043）

易用性约定（见 docs/design/frontend-page-design.md）：
- 列表返回 total，前端可直接渲染分页
- 错误文案可读，不出现"系统异常"
"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from app.api.deps import (
    CurrentPrincipal,
    DbSession,
    Forbidden,
    NotFound,
    visible_departments,
    load_subtree_department_ids,
)
from app.api.auth import ApiError
from app.services.employee_access import employee_access
from app.services.field_visibility import personnel_view
from app.core.login_access import current_login
from app.models.system import Department, Employee, User
from app.services.org_tree import build_path, compute_level

router = APIRouter(prefix="/api/v1", tags=["org"])


async def _current_department_scope(request, db, principal):
    # 所有业务写入等待结束后复核；角色已变更时，旧登录不能提交。
    await current_login(request, db, lock=True)
    if principal.employee_id is not None:
        await db.scalar(select(Employee).where(Employee.id == principal.employee_id)
                        .execution_options(populate_existing=True))
    return await visible_departments(db, principal)


# ---------- Schemas ----------
class DepartmentCreate(BaseModel):
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=128)
    parent_id: int | None = None
    sort_no: int = 0


class DepartmentUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    parent_id: int | None = None
    sort_no: int | None = None
    status: str | None = Field(default=None, pattern="^(active|disabled)$")


class DepartmentOut(BaseModel):
    id: int
    code: str
    name: str
    parent_id: int | None
    level: int
    status: str
    sort_no: int
    leader_can_receive: bool | None = None
    has_leader: bool = False
    leader_name: str | None = None
    leader_id: int | None = None


class DepartmentLeaderChange(BaseModel):
    leader_employee_id: int | None = Field(ge=1)
    expected_leader_id: int | None = Field(ge=1)


class EmployeeOut(BaseModel):
    id: int
    employee_no: str
    name: str
    department_id: int | None
    position_id: int | None
    manager_id: int | None
    status: str
    hire_date: datetime | None


class PageOut(BaseModel):
    total: int
    items: list[dict]


# ---------- 部门 ----------
@router.get("/departments", response_model=list[DepartmentOut])
async def list_departments(db: DbSession, principal: CurrentPrincipal) -> list[DepartmentOut]:
    """部门列表。

    数据范围：无部门可见权限的用户只能看到自己的部门及下级；
    全公司范围/超级管理员看到全部。
    """
    if not principal.has_permission("department:read"):
        raise Forbidden("department:read")
    visible = await visible_departments(db, principal)
    stmt = select(Department).order_by(Department.level, Department.sort_no, Department.id)
    if visible is not None:
        if not visible:
            # 无任何可见部门：最多只能看自己所在部门（若有）
            return []
        stmt = stmt.where(Department.id.in_(visible))
    rows = (await db.execute(stmt)).scalars().all()
    assigned = {d.leader_employee_id for d in rows if d.leader_employee_id is not None}
    names = {}
    if assigned:
        access = await employee_access(db, principal)
        names = dict((await db.execute(select(Employee.id, Employee.name).where(
            Employee.id.in_(assigned), access.predicate()
        ))).all())
    eligible = None
    if names and principal.has_permission("department:update"):
        eligible = set(await db.scalars(select(Employee.id).join(User, User.employee_id == Employee.id)
            .where(Employee.id.in_(names.keys()), Employee.status.in_(("active", "probation")),
                   User.status == "active").group_by(Employee.id).having(func.count(User.id) == 1)))
    return [DepartmentOut(id=d.id, code=d.code, name=d.name, parent_id=d.parent_id,
                          level=d.level, status=d.status, sort_no=d.sort_no,
                          has_leader=d.leader_employee_id is not None,
                          leader_name=names.get(d.leader_employee_id),
                          leader_can_receive=(d.leader_employee_id in eligible
                              if eligible is not None and d.leader_employee_id in names else None),
                          leader_id=d.leader_employee_id if d.leader_employee_id in names else None)
            for d in rows]


@router.patch("/departments/{department_id}/leader")
async def change_department_leader(department_id: int, payload: DepartmentLeaderChange,
                                   request: Request, db: DbSession, principal: CurrentPrincipal) -> dict:
    if not principal.has_permission("department:update"):
        raise Forbidden("department:update")
    scope = await visible_departments(db, principal)
    if scope is not None and department_id not in scope:
        raise NotFound("部门不存在或无权处理")
    dept = await db.scalar(select(Department).where(Department.id == department_id)
                           .with_for_update().execution_options(populate_existing=True))
    if dept is None or dept.status != "active":
        raise NotFound("部门不存在或已停用")
    if dept.leader_employee_id != payload.expected_leader_id:
        raise ApiError("DEPT_LEADER_CHANGED", "部门负责人已变更，请刷新部门档案后再操作。", 409)
    people = {v for v in (dept.leader_employee_id, payload.leader_employee_id) if v is not None}
    access = await employee_access(db, principal)
    await access.require_ids(db, people)
    if payload.leader_employee_id is not None:
        active = await db.scalar(select(Employee.id).where(Employee.id == payload.leader_employee_id,
            Employee.status.in_(("active", "probation"))).with_for_update())
        if active is None:
            raise NotFound("请选择在职员工担任部门负责人")
    dept.leader_employee_id = payload.leader_employee_id
    await db.flush()
    scope = await _current_department_scope(request, db, principal)
    if scope is not None and department_id not in scope:
        raise NotFound("部门不存在或无权处理")
    await (await employee_access(db, principal)).require_ids(db, people)
    await db.commit()
    return {"message": "部门负责人已保存。"}


@router.post("/departments", response_model=DepartmentOut, status_code=201)
async def create_department(
    payload: DepartmentCreate, request: Request, db: DbSession, principal: CurrentPrincipal
) -> Department:
    if not principal.has_permission("department:create"):
        raise Forbidden("department:create")

    visible = await visible_departments(db, principal)
    if visible is not None and (payload.parent_id is None or payload.parent_id not in visible):
        raise NotFound("上级部门不存在或无权处理")
    parent = None
    level = 1
    parent_path = None
    if payload.parent_id is not None:
        parent = await db.get(Department, payload.parent_id)
        if parent is None:
            raise NotFound("上级部门不存在")
        level = compute_level(parent.level)
        parent_path = parent.path

    dept = Department(
        code=payload.code,
        name=payload.name,
        parent_id=payload.parent_id,
        level=level,
        sort_no=payload.sort_no,
        status="active",
        path=build_path(0, parent_path),  # id 未生成，先占位，flush 后回填
    )
    db.add(dept)
    await db.flush()
    # flush 后拿到真实 id，回填物化路径
    dept.path = build_path(dept.id, parent_path)
    await db.flush()
    visible = await _current_department_scope(request, db, principal)
    if visible is not None and (payload.parent_id is None or payload.parent_id not in visible):
        raise NotFound("上级部门不存在或无权处理")
    await db.commit()
    await db.refresh(dept)
    return dept


@router.patch("/departments/{department_id}", response_model=DepartmentOut)
async def update_department(
    department_id: int,
    payload: DepartmentUpdate,
    request: Request,
    db: DbSession,
    principal: CurrentPrincipal,
) -> Department:
    """修改部门。移动部门时必须校验不成环（INV-001）。"""
    if not principal.has_permission("department:update"):
        raise Forbidden("department:update")

    visible = await visible_departments(db, principal)
    if visible is not None and department_id not in visible:
        raise NotFound("部门不存在或无权访问")
    dept = await db.get(Department, department_id)
    if dept is None:
        raise NotFound("部门不存在或无权访问")

    moving = payload.parent_id is not None and payload.parent_id != dept.parent_id
    descendants = await load_subtree_department_ids(db, department_id) if moving else frozenset()
    if moving:
        if visible is not None and (payload.parent_id not in visible or not descendants.issubset(visible)):
            raise NotFound("目标部门或下级部门不存在或无权处理")
        if payload.parent_id in descendants:
            raise NotFound("不能将部门移动到其下级部门中（会形成循环）")
        if await db.get(Department, payload.parent_id) is None:
            raise NotFound("目标上级部门不存在或无权处理")
    if payload.name is not None:
        dept.name = payload.name
    if payload.sort_no is not None:
        dept.sort_no = payload.sort_no
    if payload.status is not None:
        dept.status = payload.status

    # 换上级
    if payload.parent_id is not None and payload.parent_id != dept.parent_id:
        new_parent = await db.get(Department, payload.parent_id)
        if new_parent is None:
            raise NotFound("目标上级部门不存在")


        dept.parent_id = new_parent.id
        dept.level = compute_level(new_parent.level)
        dept.path = build_path(dept.id, new_parent.path)
        # 级联更新所有后代的 path 与 level
        await _cascade_path(db, dept)

    await db.flush()
    visible = await _current_department_scope(request, db, principal)
    if visible is not None:
        if department_id not in visible:
            raise NotFound("部门不存在或无权访问")
        if moving and (payload.parent_id not in visible or not descendants.issubset(visible)):
            raise NotFound("目标部门或下级部门不存在或无权处理")
    await db.commit()
    await db.refresh(dept)
    return dept


async def _cascade_path(db, dept: Department) -> None:
    # 按真实的上下级关系更新，不能先改路径再按新路径寻找旧下级。
    ids = await load_subtree_department_ids(db, dept.id)
    rows = (await db.execute(select(Department).where(Department.id.in_(ids - {dept.id})))).scalars().all()
    ready = {dept.id: dept}
    pending = {row.id: row for row in rows}
    while pending:
        progress = False
        for did, child in list(pending.items()):
            parent = ready.get(child.parent_id)
            if parent is None:
                continue
            child.path = build_path(child.id, parent.path)
            child.level = compute_level(parent.level)
            ready[did] = child
            del pending[did]
            progress = True
        if not progress:
            raise NotFound("部门上下级关系有误，请先核对组织架构")


# ---------- 员工 ----------
@router.get("/employees", response_model=PageOut)
async def list_employees(
    db: DbSession,
    principal: CurrentPrincipal,
    keyword: str | None = Query(default=None, max_length=64, description="按工号或姓名搜索"),
    department_id: int | None = Query(default=None, description="只看某部门（含下级）"),
    status: str | None = Query(default=None, pattern="^(probation|active|left)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
) -> PageOut:
    """员工列表。受数据权限过滤；越权目标不会出现在结果中。"""
    if not principal.has_permission("employee:read"):
        raise Forbidden("employee:read")

    access = await employee_access(db, principal)
    stmt = select(Employee)
    count_stmt = select(func.count(Employee.id))
    conds = [access.predicate()]

    if keyword:
        like = f"%{keyword}%"
        conds.append(or_(Employee.employee_no.ilike(like), Employee.name.ilike(like)))
    if status:
        conds.append(Employee.status == status)
    if department_id is not None:
        # 指定部门时连同其下级
        from app.api.deps import load_subtree_department_ids

        subtree = await load_subtree_department_ids(db, department_id)
        conds.append(Employee.department_id.in_(subtree or {department_id}))

    if conds:
        stmt = stmt.where(*conds)
        count_stmt = count_stmt.where(*conds)

    total = (await db.execute(count_stmt)).scalar_one()
    stmt = stmt.order_by(Employee.employee_no).offset((page - 1) * page_size).limit(page_size)
    rows = (await db.execute(stmt)).scalars().all()

    items = [
        EmployeeOut(
            id=e.id, employee_no=e.employee_no, name=e.name,
            department_id=e.department_id, position_id=e.position_id,
            manager_id=e.manager_id, status=e.status, hire_date=e.hire_date,
        ).model_dump()
        for e in rows
    ]
    return PageOut(total=total, items=personnel_view({'items': items}, principal, context='organization')['items'])


@router.get("/employees/{employee_id}", response_model=dict)
async def get_employee(
    employee_id: int, db: DbSession, principal: CurrentPrincipal
) -> dict:
    """员工详情。

    INV-041：无权访问时返回 404 而非 403，避免泄露该员工是否存在。
    """
    if not principal.has_permission("employee:read"):
        raise Forbidden("employee:read")

    access = await employee_access(db, principal)
    emp = await access.employee(db, employee_id)

    data = EmployeeOut(
        id=emp.id, employee_no=emp.employee_no, name=emp.name,
        department_id=emp.department_id, position_id=emp.position_id,
        manager_id=emp.manager_id, status=emp.status, hire_date=emp.hire_date,
    ).model_dump()

    return personnel_view(data, principal, context='organization')

@router.get("/staff-options/{purpose}")
async def staff_options(purpose: str, db: DbSession, principal: CurrentPrincipal,
                        page: int = Query(default=1, ge=1),
                        page_size: int = Query(default=200, ge=1, le=200)) -> dict:
    permissions = {"department-leader": "department:update", "insurance": "insurance:write", "insurance-coverage": "insurance:read", "training": "training:write",
                   "payroll": "payroll:calculate", "attendance": "attendance:write",
                   "leave": "leave:write", "payroll-tax": "payroll:write",
                   "piecework": "payroll:piecework_write", "salary-profiles": "payroll:read"}
    permission = permissions.get(purpose)
    if permission is None:
        raise NotFound("人员选择用途不存在")
    allowed = [permission]
    if purpose == "attendance":
        allowed = ["attendance:read", "attendance:write", "attendance:overtime_rule_manage", "leave:read", "leave:write"]
    if purpose == "piecework":
        allowed = ["payroll:piecework_read", "payroll:piecework_write", "payroll:piecework_review"]
    if not any(principal.has_permission(code) for code in allowed):
        raise Forbidden(permission)
    access = await employee_access(db, principal)
    filters = [access.predicate()]
    if purpose == "department-leader":
        filters.append(Employee.status.in_(("active", "probation")))
    query = select(Employee).where(*filters).order_by(Employee.id)
    total = (await db.execute(select(func.count(Employee.id)).where(*filters))).scalar_one()
    employees = (await db.execute(query.offset((page-1)*page_size).limit(page_size))).scalars().all()
    return {"total": total, "items": [{"id": e.id, "employee_no": e.employee_no, "name": e.name} for e in employees]}
