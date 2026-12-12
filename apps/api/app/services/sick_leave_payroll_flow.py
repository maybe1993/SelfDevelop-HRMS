"""Draft, review and finalization of a single sick-leave salary adjustment."""
from collections import defaultdict, deque
from datetime import date
from decimal import Decimal
import json

from sqlalchemy import func, or_, select

from app.models.payroll import PayrollDetail, PayrollDetailItem, PayrollTask
from app.services.absence_payroll import configuration
from app.services.leave_work_minutes import union_intervals
from app.services.overtime_intervals import subtract
from app.services.payroll_attendance_periods import saved_window
from app.services.payroll_current_detail import current_payroll_detail
from app.services.payroll_calc import PayrollRuleError, SICK_LEAVE_ADJUSTMENT, sick_leave_adjustment_item
from app.services.rule_versions import digest
from app.services.sick_leave_pay import SickLeavePayConfigError, load_employee_assessment, load_region_rule
from app.services.sick_leave_pay_attendance import SickLeaveAttendance, SickLeaveAttendanceDay, load_sick_leave_pay_attendance
from app.services.sick_leave_pay_region import load_sick_leave_region
from app.services.sick_leave_payroll_basis import ReviewedSickLeavePayDay, build_sick_leave_payroll_basis
from app.services.sick_leave_payroll_review import latest_review


REVIEW_REQUIRED = '请在这份工资的明细中核对病假工资，再重新试算后锁定。'
REVIEW_STALE = '病假工资采用的资料或核定已变化，请重新试算后再锁定。'
LOCKED_REVIEW_REQUIRED = '有一份已锁定工资的病假记录无法核对，请由薪资专员核对原工资后再试算。'
ADOPTED_REVIEWS = 'sick_leave_adopted_reviews'


def record_locked_adoption(task, details):
    """Keep the adopted review ID in the separate batch record, including zero differences."""
    adopted = {str(detail.id): detail.sick_leave_pay_basis['review_id']
               for detail in details if detail.sick_leave_pay_basis is not None}
    if not adopted:
        return
    try:
        snapshot = json.loads(task.rule_snapshot)
        if not isinstance(snapshot, dict):
            raise ValueError
    except (TypeError, ValueError):
        raise SickLeavePayConfigError('这批工资的试算记录无法核对，请重新试算后再锁定。') from None
    task.rule_snapshot = json.dumps({**snapshot, ADOPTED_REVIEWS: adopted}, ensure_ascii=False)


def _locked_attendance_rows(basis, employee_id, scheme_id, period, window):
    try:
        if basis['status'] != 'applied':
            raise ValueError
        recorded = basis['calculation']
        attendance = recorded['attendance']
        calculation = recorded['calculation']
        for proof in (recorded, attendance, calculation):
            if proof['digest'] != digest({key: value for key, value in proof.items() if key != 'digest'}):
                raise ValueError
        if (attendance['employee_id'] != employee_id
                or (attendance['start'], attendance['end']) != (window.start.isoformat(), window.end.isoformat())
                or (calculation['employee_id'], calculation['scheme_id'], calculation['pay_month'])
                    != (employee_id, scheme_id, period)):
            raise ValueError

        expected = {line['sick_day']: (line['sick_minutes'], line['refs']['attendance_ref'])
                    for line in calculation['days']}
        if not expected or len(expected) != len(calculation['days']):
            raise ValueError
        used = {}
        for day in attendance['days']:
            segments = day['sick_work_segments']
            if any(type(first) is not int or type(last) is not int or not 0 <= first < last <= 1440
                   for first, last in segments):
                raise ValueError
            minutes = sum(last - first for first, last in union_intervals(map(tuple, segments)))
            if minutes != day['sick_minutes'] or minutes != sum(last - first for first, last in segments):
                raise ValueError
            if minutes:
                day_key = day['date']
                if (not isinstance(day['local_timezone'], str) or not day['local_timezone']
                        or day_key in used or expected.get(day_key) != (minutes, day['attendance_ref'])):
                    raise ValueError
                used[day_key] = day
        if expected.keys() != used.keys():
            raise ValueError
        return used
    except (KeyError, AttributeError, TypeError, ValueError):
        raise SickLeavePayConfigError(LOCKED_REVIEW_REQUIRED) from None


def _has_sick_adjustment(detail_id):
    return select(PayrollDetailItem.id).where(
        PayrollDetailItem.detail_id == detail_id, PayrollDetailItem.amount != 0,
        func.btrim(PayrollDetailItem.formula_used, ' \t\n\r') == SICK_LEAVE_ADJUSTMENT,
    ).exists()


async def _check_relocked_sick_review(db, detail):
    """新版工资按重新锁定时保存的核定检查，包括零差额和病假取消。"""
    from hmac import compare_digest
    from app.models.payroll_reopen import PayrollReopenRevision as Revision
    from app.models.payroll_reopen_trial import PayrollReopenTrial as Trial
    from app.models.sick_leave_payroll_review import SickLeavePayrollReview
    from app.services.annual_payment_ledger import signed

    pair = (await db.execute(select(Revision, Trial).join(Trial, Trial.id == Revision.saved_trial_id)
        .where(Revision.replacement_detail_id == detail.id, Revision.review_status == 'locked',
               Revision.original_detail_id == detail.original_detail_id, Revision.revision_no == detail.revision_no,
               Trial.revision_id == Revision.id).execution_options(populate_existing=True))).one_or_none()
    try:
        if not pair:
            raise ValueError
        revision, trial = pair
        snapshot = trial.snapshot
        summary = snapshot['summary']
        if (not compare_digest(signed(snapshot), trial.calculation_ref)
                or snapshot['task_id'] != detail.task_id or snapshot['revision_id'] != revision.id
                or summary['employee_id'] != detail.employee_id or summary['period'] != detail.period
                or summary['original_detail_id'] != detail.original_detail_id):
            raise ValueError
        assessed = snapshot['calculation'].get('sick_leave')
        expected = assessed['basis'] if assessed is not None else None
        actual = detail.sick_leave_pay_basis
        if expected is None:
            if actual is not None:
                raise ValueError
            return
        submitted = assessed['submitted']
        if not actual or type(actual['review_id']) is not int or actual != dict(expected, review_id=actual['review_id']):
            raise ValueError
        review = await db.get(SickLeavePayrollReview, actual['review_id'], populate_existing=True)
        if (not review or review.detail_id != detail.id or review.version != 1
                or review.actor_id != submitted['actor_id'] or review.actor_id != trial.actor_user_id
                or review.quote_ref != submitted['quote_ref'] or review.reviewed_days != submitted['days']):
            raise ValueError
    except (TypeError, AttributeError, ValueError, KeyError):
        raise SickLeavePayConfigError(LOCKED_REVIEW_REQUIRED) from None


async def needs_original_sick_review(db, original):
    """本次没有病假时也要核对原单，避免遗失已采用的病假金额或零差额记录。"""
    if original.revision_no > 1:
        await _check_relocked_sick_review(db, original)
    if original.sick_leave_pay_basis is not None:
        return True
    raw, has_amount = (await db.execute(select(
        PayrollTask.rule_snapshot, _has_sick_adjustment(original.id),
    ).where(PayrollTask.id == original.task_id))).one()
    if has_amount:
        return True
    if not raw:
        return False
    try:
        adopted = json.loads(raw).get(ADOPTED_REVIEWS, {})
        if not isinstance(adopted, dict):
            raise ValueError
        return str(original.id) in adopted
    except (ValueError, TypeError, AttributeError):
        raise SickLeavePayConfigError(LOCKED_REVIEW_REQUIRED) from None


async def load_unsettled_attendance(db, *, employee_id, start, end, source=None, replacing_id=None):
    """Under the payroll employee lock, remove the time already adopted by locked statements."""
    attendance = await load_sick_leave_pay_attendance(db, employee_id=employee_id, start=start, end=end, source=source)
    if not attendance.days:
        return attendance
    has_sick_adjustment = _has_sick_adjustment(PayrollDetail.id)
    has_adoption_list = PayrollTask.rule_snapshot.contains(f'"{ADOPTED_REVIEWS}"', autoescape=True)
    locked = (await db.execute(select(PayrollDetail.id, PayrollDetail.sick_leave_pay_basis,
                                     PayrollTask.scheme_id, PayrollTask.period, PayrollDetail.attendance_period_basis,
                                     PayrollTask.rule_snapshot, has_sick_adjustment, PayrollDetail.revision_no)
              .join(PayrollTask, PayrollTask.id == PayrollDetail.task_id)
              .where(PayrollDetail.employee_id == employee_id, PayrollTask.status == 'locked',
                     current_payroll_detail(), PayrollDetail.id != replacing_id,
                     PayrollDetail.status.in_(('locked', 'adjusted')),
                     or_(PayrollDetail.sick_leave_pay_basis.is_not(None), has_sick_adjustment,
                         has_adoption_list, PayrollDetail.revision_no > 1))
              .order_by(PayrollDetail.id))).all()
    if not locked:
        return attendance
    days_with_pay = {day.sick_day.isoformat() for day in attendance.days}
    by_day = defaultdict(list)
    for detail_id, basis, scheme_id, period, attendance_period, batch_basis, has_amount, revision_no in locked:
        try:
            window = saved_window(period, attendance_period)
        except ValueError:
            raise SickLeavePayConfigError(LOCKED_REVIEW_REQUIRED) from None
        if window.end < start or window.start > end:
            continue
        if revision_no > 1:
            await _check_relocked_sick_review(db, await db.get(PayrollDetail, detail_id, populate_existing=True))
        if batch_basis is not None and f'"{ADOPTED_REVIEWS}"' in batch_basis:
            try:
                adoption = json.loads(batch_basis).get(ADOPTED_REVIEWS, {}).get(str(detail_id))
                if adoption is not None and (basis is None or adoption != basis.get('review_id')):
                    raise ValueError
            except (AttributeError, TypeError, ValueError):
                raise SickLeavePayConfigError(LOCKED_REVIEW_REQUIRED) from None
        if basis is None and not has_amount:
            continue
        days = _locked_attendance_rows(basis, employee_id, scheme_id, period, window)
        for day_key in days_with_pay & days.keys():
            by_day[day_key].append((detail_id, days[day_key]))

    remaining, proofs, covered = [], [], []
    for original in attendance.basis['days']:
        row = original
        date_key = row['date']
        candidates = by_day.get(date_key, ())
        if candidates:
            if any(prior['local_timezone'] != row['local_timezone'] for _, prior in candidates):
                raise SickLeavePayConfigError(f'{date_key}已锁定的病假采用不同的当地时区，请先核对原工资。')
            old_segments = [tuple(seg) for _, prior in candidates for seg in prior['sick_work_segments']]
            open_segments = subtract([tuple(seg) for seg in row['sick_work_segments']], union_intervals(old_segments))
            minutes = sum(last - first for first, last in open_segments)
            if minutes != row['sick_minutes']:
                refs = [[detail_id, prior['attendance_ref']] for detail_id, prior in candidates]
                row = dict(row, sick_minutes=minutes, sick_work_segments=[list(seg) for seg in open_segments],
                           earlier_payroll=refs, attendance_ref=digest([row['attendance_ref'], refs, open_segments]))
                covered.append(date_key)
        proofs.append(row)
        if row['sick_minutes']:
            remaining.append(SickLeaveAttendanceDay(date.fromisoformat(date_key), row['scheduled_minutes'],
                row['sick_minutes'], row['attendance_ref']))
    if not covered:
        return attendance
    basis = dict(attendance.basis, days=proofs, covered_by_locked_payroll=covered)
    basis.pop('digest')
    return SickLeaveAttendance(tuple(remaining), dict(basis, digest=digest(basis)))


async def _rule_sources(db, employee_id, attendance):
    days, issues = [], []
    for day in attendance.days:
        identity = dict(date=day.sick_day.isoformat(), attendance_ref=day.attendance_ref,
                        scheduled_minutes=day.scheduled_minutes, sick_minutes=day.sick_minutes,
                        duration_mode=None, region=None, rule_id=None, assessment_id=None)
        try:
            region = await load_sick_leave_region(db, employee_id, day.sick_day)
            rule = await load_region_rule(db, region.policy_code, day.sick_day)
            identity.update(duration_mode=rule.duration_mode, rule_id=rule.id,
                region=[region.policy_code, region.policy_id, region.policy_effective_from.isoformat(),
                        region.employee_insurance_id, region.monthly_change_id])
            identity['assessment_id'] = (await load_employee_assessment(db, employee_id, day.sick_day)).id
        except SickLeavePayConfigError as exc:
            issues.append(f'{day.sick_day}：{exc}')
        days.append(identity)
    return days, issues


async def build_quote(db, *, employee_id, scheme_id, period, attendance, day_count, items, original):
    days, issues = await _rule_sources(db, employee_id, attendance)
    item = sick_leave_adjustment_item(items)
    if item is None:
        issues.append('请先在该工资方案中将病假工资差额单列为允许负数的收入项目。')
    content = dict(employee_id=employee_id, scheme_id=scheme_id, period=period,
        attendance_digest=attendance.basis['digest'], day_count=day_count, original=original,
        salary_item_digest=digest(configuration(items)), days=days, item_code=item.code if item else None,
        reason=' '.join(issues[:3]) if issues else None)
    return dict(content, quote_ref=digest(content))


def original_reference(before, fields):
    # Use the original scheme run with a zero difference, including statistical dependencies.
    return dict(field_digest=digest({key: str(value) for key, value in fields.items()}),
        items=[dict(code=item.code, name=item.name, amount=str(item.amount), type=item.item_type)
               for item in before.items if item.item_type == 'income' and item.amount > 0])


def _can_allocate_original_items(items, claimed):
    """Check that the amounts can be covered by the selected items without using any income twice."""
    source, sink = ('source', None), ('sink', None)
    residual = defaultdict(dict)

    def connect(start, end, capacity):
        residual[start][end] = capacity
        residual[end][start] = Decimal(0)

    for index, (codes, amount) in enumerate(claimed.items()):
        for code in sorted(codes):
            item = ('item', code)
            if sink not in residual[item]:
                connect(item, sink, items[code])
            connect(('claim', index), item, amount)
        connect(source, ('claim', index), amount)
    remaining = sum(claimed.values(), Decimal(0))
    while remaining > 0:
        queue = deque([source])
        parents = {source: None}
        while queue and sink not in parents:
            start = queue.popleft()
            for end, capacity in residual[start].items():
                if capacity > 0 and end not in parents:
                    parents[end] = start
                    queue.append(end)
        if sink not in parents:
            return False
        path = []
        end = sink
        while end != source:
            start = parents[end]
            path.append((start, end))
            end = start
        used = min(residual[start][end] for start, end in path)
        for start, end in path:
            residual[start][end] -= used
            residual[end][start] += used
        remaining -= used
    return True


def validate_review(quote, rows):
    if quote['reason']:
        raise SickLeavePayConfigError(quote['reason'])
    days = {day['date']: day for day in quote['days']}
    if len({row['day'] for row in rows}) != len(rows) or set(days) != {row['day'] for row in rows}:
        raise SickLeavePayConfigError('请逐日核对病假，核对日期须与当前病假日期一致。')
    items = {item['code']: Decimal(item['amount']) for item in quote['original']['items']}
    claimed = defaultdict(Decimal)
    result = []
    for row in rows:
        day = days[row['day']]
        if row['attendance_ref'] != day['attendance_ref'] or row['duration_mode'] != day['duration_mode']:
            raise SickLeavePayConfigError(f'{row["day"]}的病假依据或时长算法已变化，请重新试算后核对。')
        codes = set(row['source_item_codes'])
        amount = Decimal(row['already_paid'])
        if (len(codes) != len(row['source_item_codes']) or not codes <= items.keys()
                or amount < 0 or amount > sum((items[key] for key in codes), Decimal(0))):
            raise SickLeavePayConfigError(f'{row["day"]}的已计入金额须对应原工资项目，不能超过对应项目的金额。')
        if row['duration_mode'] == 'none':
            if row['duration_days'] is not None or row['duration_ref'] is not None:
                raise SickLeavePayConfigError(f'{row["day"]}不按时长分档，请清空时长及其依据。')
        elif row['duration_days'] is None or not row['duration_ref']:
            raise SickLeavePayConfigError(f'{row["day"]}请填写已核对的病假时长及依据。')
        if amount:
            claimed[frozenset(codes)] += amount
        result.append(ReviewedSickLeavePayDay(date.fromisoformat(row['day']), row['attendance_ref'],
            row['duration_mode'], Decimal(row['duration_days']) if row['duration_days'] is not None else None,
            row['duration_ref'], amount, row['paid_ref']))
    if not _can_allocate_original_items(items, claimed):
        raise SickLeavePayConfigError('多日核对所引用的原工资项目金额不足，请核对是否重复使用了同一笔原工资。')
    return tuple(result)


async def apply_review(db, quote, attendance, reviewed_days):
    reviewed = validate_review(quote, reviewed_days)
    return await build_sick_leave_payroll_basis(db, employee_id=quote['employee_id'], scheme_id=quote['scheme_id'],
        pay_month=quote['period'], day_count_basis=quote['day_count'], attendance=attendance, reviewed_days=reviewed)


async def prepare_basis(db, *, employee_id, scheme_id, period, detail_id, attendance,
                        day_count, items, original):
    quote = await build_quote(db, employee_id=employee_id, scheme_id=scheme_id, period=period,
                              attendance=attendance, day_count=day_count, items=items, original=original)
    outcome = dict(status='pending', quote=quote, review_id=None, calculation=None)
    review = await latest_review(db, detail_id) if detail_id is not None else None
    if not quote['reason'] and review is not None and review.quote_ref == quote['quote_ref']:
        try:
            outcome.update(status='applied', review_id=review.id,
                           calculation=await apply_review(db, quote, attendance, review.reviewed_days))
        except SickLeavePayConfigError as exc:
            outcome['review_issue'] = str(exc)
    return outcome


def difference(basis):
    return Decimal(basis['calculation']['calculation']['adjustment']) if basis and basis['calculation'] else Decimal(0)


async def validate_for_lock(db, task, detail, items, window, source_bundle, day_count):
    raw = detail.sick_leave_pay_basis
    attendance = await load_unsettled_attendance(db, employee_id=detail.employee_id,
        start=window.start, end=window.end, source=source_bundle)
    if not attendance.days and raw is None:
        return
    if raw is None or raw.get('status') != 'applied':
        raise SickLeavePayConfigError(REVIEW_REQUIRED)
    old = raw['quote']
    current = await build_quote(db, employee_id=detail.employee_id, scheme_id=task.scheme_id, period=task.period,
        attendance=attendance, day_count=day_count, items=items, original=old['original'])
    review = await latest_review(db, detail.id)
    if (current != old or review is None or review.id != raw['review_id']
            or review.quote_ref != current['quote_ref']
            or await apply_review(db, current, attendance, review.reviewed_days) != raw['calculation']):
        raise SickLeavePayConfigError(REVIEW_STALE)
    stored = (await db.scalars(select(PayrollDetailItem).where(PayrollDetailItem.detail_id == detail.id,
                PayrollDetailItem.item_code == current['item_code']))).all()
    if len(stored) != 1 or stored[0].amount != difference(raw) or stored[0].item_type != 'income':
        raise SickLeavePayConfigError('病假工资差额与试算的工资项目不一致，请重新试算。')


def detail_view(detail, review=None):
    raw = detail.sick_leave_pay_basis
    if raw is None:
        return None
    quote = raw['quote']
    shown_review = None
    if review is not None and review.detail_id == detail.id:
        same_quote = review.quote_ref == quote['quote_ref']
        days = [{key: value for key, value in row.items() if key not in ('day', 'source_item_codes')}
                | {'date': row['day'], 'item_codes': row['source_item_codes']} for row in review.reviewed_days]
        shown_review = dict(id=review.id, days=days if same_quote else [])
    calculation = raw['calculation']['calculation'] if raw['calculation'] is not None else None
    status = raw['status']
    if detail.status == 'draft' and review is not None and review.id != raw['review_id']:
        status, calculation = 'pending', None
    return dict(status=status, quote_ref=quote['quote_ref'], reason=quote['reason'] or raw.get('review_issue'),
        can_review=quote['reason'] is None,
        days=[{key: day[key] for key in ('date', 'attendance_ref', 'scheduled_minutes', 'sick_minutes', 'duration_mode')}
              for day in quote['days']], items=quote['original']['items'], review=shown_review,
        result={key: calculation[key] for key in ('target_pay', 'already_paid', 'adjustment')} if calculation else None)
