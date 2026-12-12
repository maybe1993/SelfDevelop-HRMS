"""计件资料的精确金额、完整来源、独立审核及工资依据核对。"""
from decimal import Decimal, InvalidOperation
from sqlalchemy import select
from app.core.employment_dates import employment_day
from app.services.payroll_employment import last_pay_day
from app.models.system import Employee
from app.models.piecework import PieceworkSheet, PieceworkVersion, PieceworkReview
from app.services.payroll_calc import MAX_SALARY_AMOUNT, q2
from app.services.payroll_inputs import period_bounds
from app.services.rule_versions import digest


class PieceworkError(ValueError):
    pass


def clean_text(value, label, maximum):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > maximum:
        raise PieceworkError(f'{label}不能为空，且不能超过{maximum}个字')
    return value.strip()


def decimal4(value, label):
    if isinstance(value, (bool, float)) or value is None or len(str(value)) > 40:
        raise PieceworkError(f'{label}请填写不小于0的准确数值，最多4位小数')
    try:
        n = Decimal(str(value))
        if not n.is_finite() or n < 0 or n > Decimal('999999999') or n != n.quantize(Decimal('.0001')):
            raise ValueError()
    except (ValueError, InvalidOperation):
        raise PieceworkError(f'{label}请填写不小于0的有效数值，最多4位小数') from None
    return n


PRICE_FIELDS = {'department_id', 'price_id', 'price_scope', 'price_period', 'production_month'}


def checked_lines(rows):
    if not isinstance(rows, list) or not 1 <= len(rows) <= 200:
        raise PieceworkError('每位员工请填写1至200条计件明细；没有产量时明确填写0')
    result, seen, total = [], set(), Decimal(0)
    for row in rows:
        base = {'project', 'quantity', 'unit', 'unit_price', 'source'}
        if not isinstance(row, dict) or set(row) not in (base, base | PRICE_FIELDS, base | PRICE_FIELDS | {'work_term'}):
            raise PieceworkError('每条明细都需填写项目、数量、单位、单价和来源说明')
        quantity = decimal4(row['quantity'], '计件数量')
        price = decimal4(row['unit_price'], '计件单价')
        amount = q2(quantity * price)
        if amount >= MAX_SALARY_AMOUNT:
            raise PieceworkError('单条计件金额过大，请先核对数量和单价')
        item = dict(project=clean_text(row['project'], '计件项目', 100), quantity=format(quantity, '.4f'),
                    unit=clean_text(row['unit'], '计量单位', 20), unit_price=format(price, '.4f'),
                    source=clean_text(row['source'], '来源说明', 500), amount=format(amount, '.2f'))
        if 'price_id' in row:
            if (type(row['price_id']) is not int or row['price_id'] <= 0 or
                    type(row['department_id']) is not int or row['department_id'] <= 0 or
                    row['price_scope'] not in ('company', 'department', 'employee')):
                raise PieceworkError('这条明细的单价依据不完整，请重新核对。')
            checked_period(row['production_month'])
            checked_period(row['price_period'])
            if row['price_period'] > row['production_month']:
                raise PieceworkError('计件单价在生产月份尚未生效，请重新核对。')
            item.update({key: row[key] for key in PRICE_FIELDS})
            if 'work_term' in row:
                from datetime import date
                try:
                    start = date.fromisoformat(row['work_term'])
                except (TypeError, ValueError):
                    raise PieceworkError('请核对本段工作的开始日期。') from None
                if str(start) != row['work_term'] or str(start)[:7] != row['production_month']:
                    raise PieceworkError('本段工作日期应在生产月份内。')
                item['work_term'] = row['work_term']
        marker = digest(item)
        if marker in seen:
            raise PieceworkError('出现完全相同的计件明细，请先核对是否重复录入')
        seen.add(marker); result.append(item); total += amount
    if total >= MAX_SALARY_AMOUNT:
        raise PieceworkError('本月计件合计过大，请先核对数量和单价')
    return result, q2(total)


def checked_period(period):
    try:
        return period_bounds(period)
    except (ValueError, ArithmeticError, TypeError):
        raise PieceworkError('计件月份无效，请重新选择年月') from None


def check_employment(employee, period, *, window=None):
    start, end = (window.start, window.end) if window else checked_period(period)
    if not employee.hire_date or (employee.status == 'left' and not employee.leave_date):
        raise PieceworkError('员工任职日期不完整，请先核对入职、离职日期')
    try: pay_end = last_pay_day(employee)
    except ValueError as exc: raise PieceworkError(str(exc)) from None
    if employment_day(employee.hire_date) > end or (pay_end is not None and pay_end < start):
        raise PieceworkError('计件月份与员工任职日期不符，请重新核对')


def version_payload(row):
    return dict(sheet_id=row.sheet_id, version=row.version, previous_version_id=row.previous_version_id, request_key=row.request_key,
                created_by=row.created_by, source_type=row.source_type, reason=row.reason,
                lines=row.lines, amount=format(row.amount, '.2f'))


def check_version(row):
    try:
        original = [{k: v for k, v in line.items() if k != 'amount'} for line in row.lines]
        lines, amount = checked_lines(original)
        if (lines != row.lines or amount != row.amount or row.source_type not in ('manual', 'import')
                or clean_text(row.reason, '提交说明', 500) != row.reason
                or row.digest != digest(version_payload(row))):
            raise ValueError()
    except (ValueError, TypeError, KeyError, ArithmeticError):
        raise PieceworkError('计件资料无法完整核对，请先核对原提交记录；本次未采用该金额') from None


async def latest_version(db, sheet_id):
    return (await db.scalars(select(PieceworkVersion).where(PieceworkVersion.sheet_id == sheet_id)
        .order_by(PieceworkVersion.version.desc()).limit(1).execution_options(populate_existing=True))).one_or_none()


async def review_of(db, version_id):
    return (await db.scalars(select(PieceworkReview).where(PieceworkReview.version_id == version_id)
                            .execution_options(populate_existing=True))).one_or_none()


def check_review(version, review):
    if (review.version_id != version.id or review.version_digest != version.digest
            or review.action not in ('approved', 'rejected') or review.actor_id == version.created_by
            or not isinstance(review.reason, str) or not review.reason.strip()):
        raise PieceworkError('计件审核记录无法核对，请联系HR检查，本次未采用该金额')


async def require_editable(db, employee_id, period):
    from app.models.payroll import PayrollDetail
    locked = (await db.scalars(select(PayrollDetail.id).where(PayrollDetail.employee_id == employee_id,
        PayrollDetail.period == period, PayrollDetail.status.in_(['locked', 'adjusted'])).limit(1))).first()
    if locked is not None:
        raise PieceworkError('该员工原工资期的工资已经锁定，请通过工资调整单补发或更正计件工资。')


async def approved_basis(db, employee_id, period, *, employee=None, window=None):
    checked_period(period)
    sheet = (await db.scalars(select(PieceworkSheet).where(PieceworkSheet.employee_id == employee_id,
        PieceworkSheet.period == period))).one_or_none()
    if sheet is None:
        employee = employee or await db.get(Employee, employee_id)
        if employee and employee.last_pay_date and employee.leave_date:
            from app.services.payroll_attendance_periods import attendance_windows
            if window is None:
                try:
                    window = (await attendance_windows(db, [employee_id], period))[employee_id]
                except ValueError as exc:
                    raise PieceworkError(str(exc)) from None
            work_end = employment_day(employee.leave_date)
            pay_end = last_pay_day(employee)
            if work_end < window.start <= pay_end:
                proof = dict(policy='piecework-no-work-dates-v1', employee_id=employee_id, period=period,
                             last_work_date=str(work_end), last_pay_date=str(pay_end),
                             start_date=str(window.start), end_date=str(window.end), amount='0.00')
                proof['digest'] = digest(proof)
                return proof
        raise PieceworkError('本月没有计件资料，请先录入并由另一位有审核权限的薪资专员审核；没有产量时明确填0')
    version = await latest_version(db, sheet.id)
    if version is None:
        raise PieceworkError('本月计件资料不完整，请先补齐并提交审核')
    check_version(version)
    review = await review_of(db, version.id)
    if review is None:
        raise PieceworkError('最新计件资料尚未审核，请由另一位有审核权限的薪资专员审核后再试算')
    check_review(version, review)
    if review.action != 'approved':
        raise PieceworkError('最新计件资料未通过审核，请更正后重新提交，本次未采用旧金额')
    # 原审核记录保留。任职发生变化时，不允许将上一段未拆分的产量直接带入返聘工资。
    from app.models.hr import LifecycleEvent
    if await db.scalar(select(LifecycleEvent.id).where(
            LifecycleEvent.employee_id == employee_id, LifecycleEvent.action == 'rehire').limit(1)):
        from app.services.piecework_prices import production_options, check_work_terms
        if window is None:
            from app.services.payroll_attendance_periods import attendance_windows
            try:
                window = (await attendance_windows(db, [employee_id], period))[employee_id]
            except ValueError as exc:
                raise PieceworkError(str(exc)) from None
        _, ranges = await production_options(db, employee or await db.get(Employee, employee_id), window)
        check_work_terms(version.lines, ranges)
    elif any('work_term' in line for line in version.lines):
        raise PieceworkError('原计件记录的任职日期已变化，请重新提交并审核。')
    proof = dict(policy='piecework-approved-v1', sheet_id=sheet.id, employee_id=employee_id, period=period,
                 version_id=version.id, version=version.version, created_at=version.created_at.isoformat(),
                 parameters=version_payload(version), version_digest=version.digest,
                 review=dict(id=review.id, actor_id=review.actor_id, reason=review.reason,
                             created_at=review.created_at.isoformat(), version_digest=review.version_digest),
                 amount=format(version.amount, '.2f'))
    proof['digest'] = digest(proof)
    return proof


async def validate_payroll_basis(db, task, detail, items):
    from app.services.payroll_calc import piecework_item
    uses = piecework_item(items)
    proof = detail.piecework_payroll_basis
    if uses is None:
        if proof is not None:
            raise PieceworkError('工资方案的计件配置已变化，请重新试算后再锁定')
        return
    current = await approved_basis(db, detail.employee_id, task.period)
    if current != proof:
        raise PieceworkError('计件资料或审核依据已变化，请重新试算后再锁定工资')
    from app.models.payroll import PayrollDetailItem
    row = (await db.scalars(select(PayrollDetailItem).where(PayrollDetailItem.detail_id == detail.id,
                          PayrollDetailItem.item_code == uses.code))).one_or_none()
    if (row is None or row.item_type != 'income' or not isinstance(row.formula_used, str)
            or row.formula_used.strip() != 'piecework_pay'
            or row.amount != Decimal(current['amount'])):
        raise PieceworkError('计件工资项目与已审核金额不一致，请重新试算后再锁定')


def explanation(detail):
    proof = detail.piecework_payroll_basis
    if not isinstance(proof, dict):
        return None
    if proof.get('policy') == 'piecework-no-work-dates-v1':
        return dict(period=proof['period'], amount=proof['amount'], lines=[], submitted_at=None, reviewed_at=None,
                    message='本期仍在计薪，最后工作日期早于本期，计件收入为0元。')
    return dict(period=proof['period'], amount=proof['amount'], lines=proof['parameters']['lines'],
                submitted_at=proof['created_at'], reviewed_at=proof['review']['created_at'],
                message='本月计件收入按已审核数量乘单价计算，未再次按出勤比例折减；已锁定工资保留当时的明细。')
