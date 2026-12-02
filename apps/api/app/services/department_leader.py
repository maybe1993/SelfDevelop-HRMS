"""部门档案核对和实际派单使用同一份在职、可用账号条件。"""
from sqlalchemy import func, select

from app.models.system import Employee, User


def available_leader_accounts():
    return (select(Employee.id, func.min(User.id).label("account_id"))
            .join(User, User.employee_id == Employee.id)
            .where(Employee.status.in_(("active", "probation")), User.status == "active")
            .group_by(Employee.id).having(func.count(User.id) == 1))
