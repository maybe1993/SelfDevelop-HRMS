"""根据实际工作部门、计件月份和已配置的价格为新提交取价。"""
from sqlalchemy import and_, or_, select
from app.core.employment_dates import employment_day
from app.models.hr import LifecycleEvent
from app.models.piecework import PieceworkPrice
from app.services.piecework import PieceworkError, checked_lines, clean_text, decimal4
from app.services.secondment import active_in, date_segments


async def work_departments(db, employee, first, last):
    if employee.hire_date:
        first = max(first, employment_day(employee.hire_date))
    if employee.leave_date:
        last = min(last, employment_day(employee.leave_date))
    if first > last:
        return set()
    moves = select(LifecycleEvent).where(
        LifecycleEvent.employee_id == employee.id, LifecycleEvent.action == 'transfer',
        LifecycleEvent.department_before.is_distinct_from(LifecycleEvent.department_after),
    ).order_by(LifecycleEvent.effective_date, LifecycleEvent.id)
    in_period = (await db.scalars(moves.where(LifecycleEvent.effective_date.between(first, last)))).all()
    later = await db.scalar(moves.where(LifecycleEvent.effective_date > last).limit(1))
    home = later.department_before if later else employee.department_id
    loans = (await db.scalars(active_in(employee.id, first, last))).all()
    if in_period and in_period[-1].department_after != home:
        raise PieceworkError('员工本期调动记录与部门档案不一致，请先核对实际工作部门。')
    if home is None:
        raise PieceworkError('本期实际工作部门不明确，请先核对员工档案和调动记录。')
    segments = date_segments(first, last, loans, in_period, home_department_id=home)
    return {segment.department_id for segment in segments}


def same_scope(employee_id, department_id):
    return and_(PieceworkPrice.employee_id == employee_id, PieceworkPrice.department_id == department_id)


async def rates_for(db, projects, period, employee_id, departments):
    query = select(PieceworkPrice).where(
        PieceworkPrice.project.in_(projects), PieceworkPrice.effective_period <= period,
        or_(same_scope(employee_id, None), same_scope(None, None),
            PieceworkPrice.department_id.in_(departments)),
    ).order_by(PieceworkPrice.effective_period.desc(), PieceworkPrice.id.desc())
    result = {}
    for rate in await db.scalars(query):
        result.setdefault((rate.project, rate.unit, rate.employee_id, rate.department_id), rate)
    return result


def select_price(rates, employee_id, department_id, project, unit):
    for person, team in ((employee_id, None), (None, department_id), (None, None)):
        rate = rates.get((project, unit, person, team))
        if rate is not None:
            return rate
    raise PieceworkError(f'“{project}”（{unit}）在本月没有适用的计件单价，请先设置单价后再提交。')


def inputs(line):
    required = {'project', 'quantity', 'unit', 'source'}
    if not isinstance(line, dict) or not required <= line.keys() <= required | {'unit_price', 'department_id', 'price_id'}:
        raise PieceworkError('请填写计件项目、单位、数量和来源说明，并核对实际工作部门。')
    for key in ('department_id', 'price_id'):
        if key in line and (type(line[key]) is not int or line[key] < 1):
            raise PieceworkError('请重新选择实际工作部门和适用的计件单价。')
    return dict(project=clean_text(line['project'], '计件项目', 100),
                quantity=format(decimal4(line['quantity'], '计件数量'), '.4f'),
                unit=clean_text(line['unit'], '计量单位', 20),
                source=clean_text(line['source'], '来源说明', 500))


def same_submission(raw, stored):
    if len(raw) != len(stored):
        return False
    for line, old in zip(raw, stored):
        if any(old.get(k) != v for k, v in inputs(line).items()):
            return False
        if 'unit_price' in line and format(decimal4(line['unit_price'], '计件单价'), '.4f') != old['unit_price']:
            return False
        if any(k in line and line[k] != old.get(k) for k in ('department_id', 'price_id')):
            return False
    return True


def covers_departments(access, employee_id, departments):
    return access.unrestricted or access.own_id == employee_id or departments <= access.departments


def can_read_version(access, employee_id, version):
    departments = {line['department_id'] for line in version.lines if 'department_id' in line}
    return covers_departments(access, employee_id, departments)


async def priced_lines(db, employee, period, window, raw, access):
    departments = await work_departments(db, employee, window.start, window.end)
    if not departments:
        raise PieceworkError('本期没有可核对的工作部门，请先核对员工的工作日期。')
    # 一张月度资料可能包含多个部门；整单录入和审核须能查看完整的工资依据。
    if not covers_departments(access, employee.id, departments):
        raise PieceworkError('本月的产量涉及多个部门，请交由负责全部相关部门的薪资专员汇总提交。')
    parsed = [inputs(line) for line in raw]
    rates = await rates_for(db, {line['project'] for line in parsed}, period, employee.id, departments)
    for line, client in zip(parsed, raw):
        department = client.get('department_id')
        if department is None and len(departments) == 1:
            department = next(iter(departments))
        if department not in departments:
            raise PieceworkError('请按员工本期实际工作的部门分别登记产量，每条明细选择一个实际工作部门。')
        rate = select_price(rates, employee.id, department, line['project'], line['unit'])
        if ('price_id' in client and client['price_id'] != rate.id
                or 'unit_price' in client and decimal4(client['unit_price'], '计件单价') != rate.unit_price):
            raise PieceworkError(f'“{rate.project}”的单价与本月设置不一致，请核对最新单价后重新提交。')
        line.update(unit_price=format(rate.unit_price, '.4f'), department_id=department,
                    price_id=rate.id, price_scope=rate.scope, price_period=rate.effective_period)
    return checked_lines(parsed)
