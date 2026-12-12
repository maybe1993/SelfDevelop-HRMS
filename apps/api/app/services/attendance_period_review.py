"""保存员工实际看到的周期数据并核对每一步引用的版本。"""
from datetime import timedelta

from sqlalchemy import and_, func, or_, select

from app.api.auth import ApiError
from app.core.employment_dates import employment_day
from app.models.attendance_period_review import (
    AttendancePeriodDecision as Decision, AttendancePeriodResponse as Response,
    AttendancePeriodReview as Review, AttendancePeriodRevision as Revision,
)
from app.models.system import Employee, User
from app.services import attendance_locks
from app.services.attendance_freshness import status as attendance_status
from app.services.attendance_punctuality import display_punctuality, period_punctuality
from app.services.employment_cutoffs import shanghai_today
from app.services.exempt_attendance_result import display
from app.services.rule_versions import digest


def conflict(message):
    return ApiError('ATTENDANCE_PERIOD_REVIEW_REQUIRED', message, 409)


async def snapshot(db, employee, start, end, *, include_punctuality=True):
    first = max(start, employment_day(employee.hire_date)) if employee.hire_date else start
    last = min(end, employment_day(employee.leave_date)) if employee.leave_date else end
    if first > last or (employee.status == 'left' and employee.leave_date is None):
        raise conflict('员工在所选期间的任职日期无法核对，请先查看人事档案。')
    rows, pending = await attendance_status(db, [employee.id], first, last)
    by_date = {row.work_date: row for row in rows}
    totals = dict(scheduled_minutes=0, actual_minutes=0, leave_minutes=0, overtime_minutes=0,
                  late_minutes=0, early_leave_minutes=0, missing_punch_days=0, absent_days=0)
    days = []
    measured = []
    for offset in range((last-first).days + 1):
        day = first + timedelta(days=offset)
        row = by_date.get(day)
        if row is None or (employee.id, day) in pending:
            raise conflict(f'{day}的考勤结果待核对，请补齐排班或重算考勤后再发布。')
        shown = display(row)
        overtime = sum(getattr(row, key) or 0 for key in ('workday_ot_minutes','restday_ot_minutes','holiday_ot_minutes'))
        values = dict(scheduled_minutes=shown['standard_minutes'], actual_minutes=shown['actual_minutes'],
            leave_minutes=shown['leave_minutes'], overtime_minutes=overtime, late_minutes=shown['late_minutes'],
            early_leave_minutes=shown['early_leave_minutes'], missing_punch_days=int(shown['is_missing_punch']),
            absent_days=int(shown['is_absent']))
        for key,value in values.items():
            if type(value) is not int or value < 0:
                raise conflict(f'{day}的考勤分钟或异常资料无法核对，请重新检查。')
            totals[key] += value
        days.append([str(day), row.id, row.input_signature, row.basis_event_id, shown, overtime])
        if include_punctuality:
            reading = display_punctuality(row, shown)
            measured.append(reading)
            days[-1].append(reading)
    summary = dict(**totals, days=len(days), period_start=str(first), period_end=str(last))
    if include_punctuality:
        summary['punctuality'] = period_punctuality(measured)
    return summary, digest([employee.id, str(start), str(end), days])


async def latest(db, review_id):
    return await db.scalar(select(Revision).where(Revision.review_id == review_id).order_by(Revision.id.desc()).limit(1))


async def replies(db, revision_id):
    response = await db.scalar(select(Response).where(Response.revision_id == revision_id))
    decision = await db.scalar(select(Decision).where(Decision.revision_id == revision_id))
    return response, decision


def view(review, revision, response, decision, *, employee_name=None, locked_ids=()):
    overdue = revision.deadline < shanghai_today()
    if decision:
        state = 'kept' if decision.action == 'keep' else 'locked' if decision.lock_id in locked_ids else 'unlocked'
    elif response:
        state = response.action
    else:
        state = 'overdue' if overdue else 'waiting'
    result = dict(id=review.id, start_date=review.start_date, end_date=review.end_date,
        revision_id=revision.id, previous_revision_id=revision.previous_id, deadline=revision.deadline,
        published_at=revision.created_at, publication_reason=revision.reason, summary=revision.summary,
        state=state, can_respond=state == 'waiting',
        response=dict(id=response.id, action=response.action, comment=response.comment,
                      at=response.created_at) if response else None,
        decision=dict(id=decision.id, action=decision.action, reason=decision.reason,
                      lock_id=decision.lock_id, reused_lock=decision.reused_lock, at=decision.created_at) if decision else None)
    if employee_name is not None:
        result.update(employee_id=review.employee_id, employee_name=employee_name, published_by=revision.actor_id,
                      can_decide=not decision and (overdue or response is not None))
        if decision:
            result['decision']['actor_id'] = decision.actor_id
    return result


async def one(db, review, revision, *, employee_name=None):
    response, decision = await replies(db, revision.id)
    locks = {row.id for row, _ in await attendance_locks.active(db)} if decision and decision.lock_id else ()
    return view(review, revision, response, decision, employee_name=employee_name, locked_ids=locks)


async def listing(db, employee_filter, *, page, page_size, managed=False, due_only=False):
    last_revision = (select(Revision.review_id, func.max(Revision.id).label('id')).group_by(Revision.review_id)).subquery()
    statement = (select(Review, Revision, Response, Decision, Employee.name)
        .join(Employee, Employee.id == Review.employee_id)
        .join(last_revision, last_revision.c.review_id == Review.id)
        .join(Revision, Revision.id == last_revision.c.id)
        .outerjoin(Response, Response.revision_id == Revision.id)
        .outerjoin(Decision, Decision.revision_id == Revision.id)
        .where(employee_filter))
    if due_only:
        statement = statement.where(Decision.id.is_(None), or_(Response.action == 'feedback',
            and_(Response.id.is_(None), Revision.deadline < shanghai_today())))
    total = await db.scalar(select(func.count()).select_from(statement.subquery()))
    records = (await db.execute(statement.order_by(Revision.deadline.desc(), Review.id.desc())
                     .offset((page-1)*page_size).limit(page_size))).all()
    locks = ()
    if any(decision and decision.lock_id for _,_,_,decision,_ in records):
        locks = {row.id for row, _ in await attendance_locks.active(db)}
    return dict(total=total, items=[view(review, revision, response, decision, locked_ids=locks,
        employee_name=name if managed else None) for review, revision, response, decision, name in records])


async def history(db, review, *, employee_name=None):
    records = (await db.execute(select(Revision, Response, Decision)
        .outerjoin(Response, Response.revision_id == Revision.id)
        .outerjoin(Decision, Decision.revision_id == Revision.id)
        .where(Revision.review_id == review.id).order_by(Revision.id.desc()))).all()
    locks = ()
    if any(decision and decision.lock_id for _,_,decision in records):
        locks = {row.id for row, _ in await attendance_locks.active(db)}
    actor_names = {}
    if employee_name is not None:
        actor_ids = {revision.actor_id for revision,_,_ in records}
        actor_ids.update(decision.actor_id for _,_,decision in records if decision)
        users = (await db.scalars(select(User).where(User.id.in_(actor_ids)))).all()
        actor_names = {user.id: user.display_name or user.username for user in users}
    output = []
    for index, (revision, response, decision) in enumerate(records):
        item = view(review, revision, response, decision, employee_name=employee_name, locked_ids=locks)
        item['superseded'] = index > 0
        if employee_name is not None:
            item['published_by_name'] = actor_names.get(revision.actor_id)
            if decision:
                item['decision']['actor_name'] = actor_names.get(decision.actor_id)
        if item['superseded']:
            item['can_respond'] = False
            item['can_decide'] = False
        output.append(item)
    return output


async def publish(db, person, payload, actor_id):
    reason = payload.reason.strip()
    today = shanghai_today()
    start, end = payload.start_date, payload.end_date
    if not reason or end < start or (end-start).days > 370:
        raise conflict('请填写发布原因和有效的周期起止日期，单次最多 371 天。')
    previous_request = await db.scalar(select(Revision).where(
        Revision.actor_id == actor_id, Revision.request_id == str(payload.request_id)))
    if previous_request:
        original = await db.get(Review, previous_request.review_id)
        if (original.employee_id, original.start_date, original.end_date, previous_request.deadline,
            previous_request.reason, previous_request.previous_id) != (
                person.id, start, end, payload.deadline, reason, payload.expected_revision_id):
            raise conflict('上次发布已使用这个提交编号，请重新打开后核对。')
        return original, previous_request
    if end >= today or payload.deadline < today:
        raise conflict('请在周期结束后发布，并填写今天或之后的回复截止日期。')
    periods = (await db.scalars(select(Review).where(Review.employee_id == person.id,
        Review.start_date <= end, Review.end_date >= start))).all()
    review = next((record for record in periods if (record.start_date, record.end_date) == (start, end)), None)
    if periods and (review is None or len(periods) != 1):
        raise conflict('该员工已有相交的确认期间，请核对原记录，避免重复发送。')
    old = await latest(db, review.id) if review else None
    if (old.id if old else None) != payload.expected_revision_id:
        raise conflict('确认摘要的版本已更新，请重新打开后核对。')
    summary, proof = await snapshot(db, person, start, end)
    if review is None:
        review = Review(employee_id=person.id, start_date=start, end_date=end)
        db.add(review)
        await db.flush()
    revision = Revision(review_id=review.id, deadline=payload.deadline, summary=summary, source_digest=proof,
        previous_id=old.id if old else None, request_id=str(payload.request_id), actor_id=actor_id, reason=reason)
    db.add(revision)
    await db.flush()
    return review, revision


async def respond(db, person, review, payload, actor_id):
    revision = await latest(db, review.id)
    if revision is None or revision.id != payload.revision_id:
        raise conflict('这份考勤摘要已更新，请刷新后查看新版本。')
    comment = (payload.comment or '').strip() or None
    if payload.action == 'feedback' and comment is None:
        raise conflict('请填写有异议的日期和情况，方便考勤管理员核对。')
    if payload.action == 'confirmed' and comment is not None:
        raise conflict('如果需要补充说明，请选择有异议。')
    response, decision = await replies(db, revision.id)
    if response:
        if response.action == payload.action and response.comment == comment:
            return revision
        raise conflict('已保存本版回复。需要补充时请联系考勤管理员核对原反馈。')
    if decision or revision.deadline < shanghai_today():
        raise conflict('本次回复期限已过或已办理，请联系考勤管理员。')
    if payload.action == 'confirmed':
        # 原来发出的摘要只按当时展示的内容核对，保留历史依据。
        _, proof = await snapshot(db, person, review.start_date, review.end_date,
                                  include_punctuality='punctuality' in revision.summary)
        if proof != revision.source_digest:
            raise conflict('发布后考勤资料有变化，请联系考勤管理员发送新的摘要。')
    db.add(Response(revision_id=revision.id, actor_id=actor_id, action=payload.action, comment=comment))
    await db.flush()
    return revision


async def decide(db, person, review, payload, actor_id):
    revision = await latest(db, review.id)
    reason = payload.reason.strip()
    if revision is None or revision.id != payload.revision_id:
        raise conflict('考勤摘要已更正，请查看新版本后再处理。')
    if not reason:
        raise conflict('请填写本次办理的原因。')
    response, decision = await replies(db, revision.id)
    response_id = response.id if response else None
    if payload.response_id != response_id:
        raise conflict('员工回复已变化，请刷新并核对其回复后再处理。')
    if decision:
        if decision.action == payload.action and decision.reason == reason:
            return revision
        raise conflict('本版摘要已有原办理决定，请查看原记录。')
    if not response and revision.deadline >= shanghai_today():
        raise conflict('员工仍可在期限内回复，请等待其回复或等到期后再处理。')
    lock_id, reused = None, False
    if payload.action == 'lock':
        # 原来发出的摘要只按当时展示的内容核对，保留历史依据。
        _, proof = await snapshot(db, person, review.start_date, review.end_date,
                                  include_punctuality='punctuality' in revision.summary)
        if proof != revision.source_digest:
            raise conflict('考勤资料与员工看到的摘要不同，请先发送更正后的摘要。')
        existing = next((row for row, _ in await attendance_locks.active(db)
            if person.id in row.employee_ids and (row.start_date, row.end_date) == (review.start_date, review.end_date)), None)
        if existing:
            lock_id, reused = existing.id, True
        else:
            record, _ = await attendance_locks.stage_lock(db, name=f'员工周期确认 {review.start_date} 至 {review.end_date}',
                start=review.start_date, end=review.end_date, employee_ids=[person.id], reason=reason, actor_id=actor_id)
            lock_id = record.id
    db.add(Decision(revision_id=revision.id, response_id=response_id, actor_id=actor_id, action=payload.action,
                    reason=reason, lock_id=lock_id, reused_lock=reused))
    await db.flush()
    return revision
