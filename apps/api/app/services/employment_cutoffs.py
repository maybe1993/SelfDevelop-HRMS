"""仅对明确采用两日期的新档案执行截止；旧空计薪日的档案保持原规则。"""
from datetime import datetime
from zoneinfo import ZoneInfo
from sqlalchemy import select
from app.core.employment_dates import employment_day
from app.models.system import Employee


def shanghai_today():
    return datetime.now(ZoneInfo('Asia/Shanghai')).date()


def cutoff(employee):
    pay = getattr(employee, 'last_pay_date', None)
    if pay is None:
        return None
    work = employee.leave_date
    if work is None:
        raise ValueError('最后工作日尚未核对，请先联系HR补齐资料')
    # 最后工作日与最后计薪日独立，不能擅自要求二者先后顺序。
    return dict(version=1, hire_date=employment_day(employee.hire_date).isoformat() if employee.hire_date else None,
        last_work_date=employment_day(work).isoformat(), last_pay_date=employment_day(pay).isoformat())


def work_range(employee, start, end):
    value = cutoff(employee)
    if value is None:
        return start, end
    from datetime import date
    first = max(start, date.fromisoformat(value['hire_date'])) if value['hire_date'] else start
    return first, min(end, date.fromisoformat(value['last_work_date']))


def workday_allowed(employee, day):
    first, last = work_range(employee, day, day)
    return first <= day <= last


def account_expired(employee, *, today=None):
    return account_expired_after_pay_date(getattr(employee, 'last_pay_date', None), today=today)


def account_expired_after_pay_date(pay, *, today=None):
    return pay is not None and (today or shanghai_today()) > employment_day(pay)


async def login_account_expired(db, user):
    if user.employee_id is None:
        return False
    # 只查截止字段，不刷新/覆盖业务事务中正在合法修改的Employee对象。
    pay = await db.scalar(select(Employee.last_pay_date).where(Employee.id == user.employee_id))
    return account_expired_after_pay_date(pay)


async def filter_work_rows(db, rows):
    ids = sorted({row.employee_id for row in rows})
    people = {}
    for offset in range(0, len(ids), 500):
        current = (await db.scalars(select(Employee).where(Employee.id.in_(ids[offset:offset+500]))
            .execution_options(populate_existing=True))).all()
        people.update({person.id:person for person in current})
    return [row for row in rows if row.employee_id not in people or workday_allowed(people[row.employee_id],row.work_date)]


async def require_schedule_dates(db, keys):
    keys = set(keys)
    if not keys:
        return
    ids = sorted({employee_id for employee_id, _ in keys})
    people = {p.id:p for p in (await db.scalars(select(Employee).where(Employee.id.in_(ids))
        .execution_options(populate_existing=True))).all()}
    for employee_id, day in sorted(keys):
        person = people.get(employee_id)
        if person is not None and not workday_allowed(person, day):
            raise ValueError(f'{person.employee_no} 的排班日期不在已确认的工作期间内，请核对入职日期和最后工作日；本批未保存，原排班保留')
