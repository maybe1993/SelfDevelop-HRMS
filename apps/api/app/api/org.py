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

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from app.api.deps import (
    CurrentPrincipal,
    DbSession,
    Forbidden,
    NotFound,
    visible_departments,
)
from app.models.system import Department, Employee
from app.services.org_tree import build_path, compute_level, would_create_cycle

router = APIRouter(prefix="/api/v1", tags=["org"])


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
async def list_departments(db: DbSession, principal: CurrentPrincipal) -> list[Department]:
    """部门列表。

    数据范围：无部门可见权限的用户只能看到自己的部门及下级；
    全公司范围/超级管理员看到全部。
    """
    visible = await visible_departments(db, principal)
    stmt = select(Department).order_by(Department.level, Department.sort_no, Department.id)
    if visible is not None:
        if not visible:
            # 无任何可见部门：最多只能看自己所在部门（若有）
            return []
        stmt = stmt.where(Department.id.in_(visible))
    rows = (await db.execute(stmt)).scalars().all()
    return list(rows)


@router.post("/departments", response_model=DepartmentOut, status_code=201)
async def create_department(
    payload: DepartmentCreate, db: DbSession, principal: CurrentPrincipal
) -> Department:
    if not principal.has_permission("department:create"):
        raise Forbidden("department:create")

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
    await db.commit()
    await db.refresh(dept)
    return dept


@router.patch("/departments/{department_id}", response_model=DepartmentOut)
async def update_department(
    department_id: int,
    payload: DepartmentUpdate,
    db: DbSession,
    principal: CurrentPrincipal,
) -> Department:
    """修改部门。移动部门时必须校验不成环（INV-001）。"""
    if not principal.has_permission("department:update"):
        raise Forbidden("department:update")

    dept = await db.get(Department, department_id)
    if dept is None:
        raise NotFound("部门不存在或无权访问")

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

        # INV-001：把部门挂到自己的后代下会成环
        descendants = await _load_descendant_ids(db, dept)
        if would_create_cycle(dept.id, new_parent.id, descendants):
            raise NotFound("不能将部门移动到其下级部门中（会形成循环）")

        dept.parent_id = new_parent.id
        dept.level = compute_level(new_parent.level)
        dept.path = build_path(dept.id, new_parent.path)
        # 级联更新所有后代的 path 与 level
        await _cascade_path(db, dept)

    await db.commit()
    await db.refresh(dept)
    return dept


async def _load_descendant_ids(db, dept: Department) -> dict[int, set[int]]:
    """取出某部门的所有后代 id（用于成环检测）。"""
    if not dept.path:
        return {}
    from sqlalchemy import text

    rows = await db.execute(
        text("SELECT id FROM department WHERE path LIKE :p AND id <> :self_id"),
        {"p": f"{dept.path}%", "self_id": dept.id},
    )
    return {dept.id: {r[0] for r in rows}}


async def _cascade_path(db, dept: Department) -> None:
    """移动部门后，级联更新其后代的 path/level。"""
    from sqlalchemy import text

    old_prefix_guess = dept.path
    rows = (
        await db.execute(
            text("SELECT id, path, level FROM department WHERE path LIKE :p AND id <> :self_id"),
            {"p": f"{old_prefix_guess}%", "self_id": dept.id},
        )
    ).all()
    new_root_path = dept.path or ""
    new_root_level = dept.level
    for did, old_path, _lvl in rows:
        suffix = (old_path or "")[len(old_prefix_guess or ""):]
        await db.execute(
            text("UPDATE department SET path = :p, level = :l WHERE id = :id"),
            {"p": new_root_path + suffix, "l": new_root_level + suffix.count("/"), "id": did},
        )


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

    visible = await visible_departments(db, principal)
    # None = 不限制（超管/全公司）；空集 = 无任何部门可见，仅本人
    own_emp_id = principal.employee_id

    stmt = select(Employee)
    count_stmt = select(func.count(Employee.id))

    conds = []
    if visible is not None:
        if visible:
            conds.append(Employee.department_id.in_(visible))
        elif own_emp_id is not None:
            conds.append(Employee.id == own_emp_id)
        else:
            # 没有任何可见范围，直接返回空
            return PageOut(total=0, items=[])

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
    return PageOut(total=total, items=items)


@router.get("/employees/{employee_id}", response_model=dict)
async def get_employee(
    employee_id: int, db: DbSession, principal: CurrentPrincipal
) -> dict:
    """员工详情。

    INV-041：无权访问时返回 404 而非 403，避免泄露该员工是否存在。
    """
    from app.api.deps import load_employee_context, load_subtree_department_ids
    from app.services.permissions import can_access_employee

    if not principal.has_permission("employee:read"):
        raise Forbidden("employee:read")

    emp = await db.get(Employee, employee_id)
    if emp is None:
        raise NotFound("员工不存在或无权访问")

    own_id, own_dept = await load_employee_context(db, principal)
    subtree = await load_subtree_department_ids(db, own_dept)

    if not can_access_employee(
        principal,
        target_employee_id=emp.id,
        target_department_id=emp.department_id,
        own_employee_id=own_id,
        own_department_id=own_dept,
        subtree_of=subtree,
    ):
        raise NotFound("员工不存在或无权访问")

    data = EmployeeOut(
        id=emp.id, employee_no=emp.employee_no, name=emp.name,
        department_id=emp.department_id, position_id=emp.position_id,
        manager_id=emp.manager_id, status=emp.status, hire_date=emp.hire_date,
    ).model_dump()

    # 字段级脱敏：后续接入薪资/证件字段后自动生效（INV-043）
    from app.services.permissions import filter_sensitive_fields

    return filter_sensitive_fields(data, principal)