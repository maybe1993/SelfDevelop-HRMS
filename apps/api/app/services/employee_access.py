"""员工资料的统一查询范围。先由端点校验功能权限，再复用本模块限制对象。"""
from dataclasses import dataclass

from sqlalchemy import false, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import NotFound, load_employee_context, load_subtree_department_ids
from app.models.system import Department, Employee
from app.services.permissions import Principal, SCOPE_COMPANY, SCOPE_DEPT_AND_CHILDREN, visible_department_ids

EMPLOYEE_NOT_FOUND = '员工不存在或无权访问'


@dataclass(frozen=True)
class EmployeeAccess:
    unrestricted: bool
    own_id: int | None
    departments: frozenset[int]

    def predicate(self):
        if self.unrestricted:
            return true()
        terms = []
        if self.own_id is not None:
            terms.append(Employee.id == self.own_id)
        if self.departments:
            terms.append(Employee.department_id.in_(self.departments))
        return or_(*terms) if terms else false()

    def employee_ids(self):
        return select(Employee.id).where(self.predicate())

    async def employee(self, db: AsyncSession, employee_id: int) -> Employee:
        row = (await db.execute(select(Employee).where(Employee.id == employee_id, self.predicate()))).scalar_one_or_none()
        if row is None:
            raise NotFound(EMPLOYEE_NOT_FOUND)
        return row

    async def record(self, db: AsyncSession, model, record_id: int, message: str):
        row = (await db.execute(select(model).where(model.id == record_id, model.employee_id.in_(self.employee_ids())))).scalar_one_or_none()
        if row is None:
            raise NotFound(message)
        return row

    async def require_ids(self, db: AsyncSession, ids, message=EMPLOYEE_NOT_FOUND):
        requested = set(ids)
        if not requested:
            return
        allowed = set((await db.execute(select(Employee.id).where(Employee.id.in_(requested), self.predicate()))).scalars())
        if allowed != requested:
            raise NotFound(message)

    async def require_department(self, db: AsyncSession, department_id: int | None):
        # 新建或调动不能借“本人可访问”进入未授权的部门。
        if not self.unrestricted and department_id not in self.departments:
            raise NotFound('部门不存在或无权处理')
        if department_id is not None and await db.get(Department, department_id) is None:
            raise NotFound('部门不存在或无权处理')


async def employee_access(db: AsyncSession, principal: Principal) -> EmployeeAccess:
    if principal.is_super or SCOPE_COMPANY in principal.scope_map():
        return EmployeeAccess(True, principal.employee_id, frozenset())
    own_id, own_dept = await load_employee_context(db, principal)
    subtree = (await load_subtree_department_ids(db, own_dept)
               if SCOPE_DEPT_AND_CHILDREN in principal.scope_map() else frozenset())
    return EmployeeAccess(False, own_id, visible_department_ids(principal, own_dept, subtree))
