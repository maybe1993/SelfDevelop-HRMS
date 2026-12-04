"""明确排班日的缺侧补卡，与最终审批共用事务。"""
import json
from calendar import monthrange
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.models.attendance import AttendanceImportBatch, AttendancePeriod, AttendanceShift, MakeupRule, PunchRecord, ShiftSchedule
from app.models.approval import FlowActionLog, FlowInstance
from app.models.system import Employee, User
from app.services import day_assignment, day_policies, day_policy_rules
from app.services.approval_completion import CompletionError
from app.services.attendance_freshness import lock_sources
from app.services.daily_time_intervals import context_for_day
from app.services.group_timezone_history import timezone_record_for_schedule
from app.services.makeup_time import SOURCE, record_fields, snapshot
from app.services.request_contract import RESERVED, minute, normalize_detail, payload_hash
from app.services.rule_versions import digest
from app.services.actual_attendance_shifts import for_schedule
from app.services.attendance_calc import PunchRow

SHANGHAI = ZoneInfo('Asia/Shanghai')
SCOPE_FIELDS = {'employee': 'id', 'position': 'position_id', 'department': 'department_id'}


def scoped(row, employee):
    if row.scope_type == 'all':
        return True
    field = SCOPE_FIELDS.get(row.scope_type)
    if field is None:
        raise ValueError('补卡规则或锁定周期的适用范围暂无法核对')
    ids = json.loads(row.scope_values or '[]')
    if not isinstance(ids, list) or any(type(i) is not int for i in ids):
        raise ValueError('补卡适用范围资料格式有误')
    return getattr(employee, field) in ids


async def rule_for(db, employee):
    rules = (await db.execute(select(MakeupRule).where(MakeupRule.status == 'active'))).scalars().all()
    ranked = {rank: [] for rank in range(4)}
    for row in rules:
        if scoped(row, employee):
            ranked[day_policy_rules.RANK.get(row.scope_type, 0)].append(row)
        elif row.is_default:
            ranked[0].append(row)
    for rank in reversed(ranked):
        if len(ranked[rank]) > 1:
            raise ValueError('同级补卡规则有冲突，请先核对适用范围')
        if ranked[rank]:
            return ranked[rank][0]
    raise ValueError('请先设置适用的补卡规则')


def month_boundary(day, number, offset=0):
    """以目标月的最后一天承接该月没有的日期。"""
    year, month_index = divmod(day.year * 12 + day.month - 1 + offset, 12)
    month = month_index + 1
    return date(year, month, min(number, monthrange(year, month)[1]))


def monthly_count_window(day, start_number):
    start_number = start_number or 1
    start = month_boundary(day, start_number)
    if day < start:
        return month_boundary(day, start_number, -1), start
    return start, month_boundary(day, start_number, 1)


def check_submission_deadline(rule, work_date, submitted):
    if rule.deadline_mode == 'natural_days':
        if rule.defer_days_limit and (submitted - work_date).days > rule.defer_days_limit:
            raise ValueError('目标排班日已超过补卡期限')
    elif rule.deadline_mode == 'next_month_n_day':
        if not rule.next_month_deadline_day:
            raise ValueError('请先设置补卡截止日')
        deadline = month_boundary(work_date, rule.next_month_deadline_day, 1)
        if submitted > deadline:
            raise ValueError(f'目标排班日的补卡已于 {deadline} 截止')
    else:
        raise ValueError('补卡时限设置无法核对，请联系HR')


def current_period_window(period, submitted):
    end_offset, end_index = divmod(period.end_day - 1, 31)
    if (not 1 <= period.start_day <= 31 or not 1 <= period.end_day <= 62
            or period.cross_month != bool(end_offset)):
        raise ValueError('考勤周期的起止日期设置有误，请联系HR核对')
    windows = []
    for offset in (-1, 0):
        start = month_boundary(submitted, period.start_day, offset)
        end = month_boundary(submitted, end_index + 1, offset + end_offset)
        if end < start:
            raise ValueError('考勤周期的结束日早于开始日，请联系HR核对')
        if start <= submitted <= end:
            windows.append((start, end))
    if len(windows) > 1:
        raise ValueError('考勤周期的日期重叠，请联系HR核对')
    if not windows:
        raise ValueError('提交日不在已设置的考勤周期内，请联系HR核对')
    return windows[0]


def period_for_employee(periods, employee):
    matching, defaults = [], []
    for period in periods:
        excluded = json.loads(period.exclude_employee_ids or '[]')
        if not isinstance(excluded, list) or any(type(i) is not int for i in excluded):
            raise ValueError('考勤周期的排除人员设置有误，请联系HR核对')
        if employee.id in excluded:
            continue
        if period.is_default:
            defaults.append(period)
        if period.scope_type == 'employee_type' and not json.loads(period.scope_values or '[]'):
            continue
        if scoped(period, employee) and not period.is_default:
            matching.append(period)
    choices = matching or defaults
    if len(choices) > 1:
        raise ValueError('有多个适用的考勤周期，请联系HR核对')
    if not choices:
        raise ValueError('请先设置员工适用的考勤周期')
    return choices[0]


async def current_employee_period(db, employee, submitted):
    periods = (await db.execute(select(AttendancePeriod).where(
        AttendancePeriod.status == 'active'))).scalars().all()
    period = period_for_employee(periods, employee)
    start, end = current_period_window(period, submitted)
    return period, start, end


async def current_period_basis(db, employee, work_date, submitted):
    period, start, end = await current_employee_period(db, employee, submitted)
    if not start <= work_date <= end:
        raise ValueError(f'只能补当前考勤周期（{start} 至 {end}）内的排班')
    return {'id': period.id, 'start': str(start), 'end': str(end)}


async def target(db, inst, detail, employee):
    day = date.fromisoformat(detail['work_date'])
    actual = date.fromisoformat(detail['date'])
    clock = minute(detail['time'])
    value = (actual - day).days * 1440 + clock
    now = datetime.now(SHANGHAI)
    if day == date.min:
        raise ValueError('排班日期无法核对，请检查年月日')
    requested = [(actual, clock, detail['punch_type'])]
    occurrences = {detail['punch_type']: detail.get('time_occurrence')}
    if 'out_date' in detail:
        requested.append((date.fromisoformat(detail['out_date']), minute(detail['out_time']), 'punch_out'))
        occurrences['punch_out'] = detail.get('out_time_occurrence')
    history = await timezone_record_for_schedule(db, employee.id, day)
    times = {side: snapshot(history, d, t, occurrences[side]) for d, t, side in requested}
    instants = {side: datetime.fromisoformat(proof['occurred_at']) for side, proof in times.items() if proof}
    future = (any(value > now for value in instants.values()) if history else
              any((d, t) > (now.date(), now.hour * 60 + now.minute) for d, t, _ in requested))
    if future:
        raise ValueError('不能补未来的打卡')
    chosen = day_policy_rules.choose(await day_policies.active(db), employee, day, 'makeup')
    if chosen is None:
        raise ValueError('目标排班日没有启用补卡归属方案，请联系HR核对')
    version, event = chosen
    if event.action == 'stopped':
        raise ValueError('目标排班日的补卡归属方案已暂停')
    await day_policies.references(db, version.snapshot)
    rule = await rule_for(db, employee)
    if not rule.allow_makeup:
        raise ValueError('当前补卡规则不允许补卡')
    both = len(requested) == 2
    correcting = detail.get('correct_existing', False)
    if correcting and not rule.allow_punch_correction:
        raise ValueError('适用的补卡规则未开启已有打卡更正，请联系 HR')
    if both and not rule.allow_both_punches:
        raise ValueError('适用的补卡规则未开启同时补两张卡，请联系 HR')
    allowed = set((rule.allowed_types or '').replace('，', ',').split(',')) - {''}
    if not correcting and allowed and '缺卡' not in {part.strip() for part in allowed}:
        raise ValueError('当前补卡规则不允许补缺卡')
    if rule.belong_mode != 'schedule_day':
        raise ValueError('当前补卡规则须采用排班日归属，请联系HR核对')
    note = detail.get('note', '').strip()
    if rule.require_reason and not note:
        raise ValueError('请填写补卡原因')
    if rule.reasons and note not in json.loads(rule.reasons):
        raise ValueError('请填写补卡规则中允许的原因')
    submitted = inst.created_at.astimezone(SHANGHAI).date()
    period_basis = None
    if rule.deadline_mode == 'current_month':
        period_basis = await current_period_basis(db, employee, day, submitted)
    else:
        check_submission_deadline(rule, day, submitted)

    await require_unlocked_period(db, employee)

    dates = [day + timedelta(days=offset) for offset in (-1, 0, 1)]
    rows = (await db.execute(select(ShiftSchedule.work_date, AttendanceShift).join(
        AttendanceShift, AttendanceShift.id == ShiftSchedule.shift_id).where(
        ShiftSchedule.employee_id == employee.id, ShiftSchedule.work_date.in_(dates)))).all()
    if len(rows) != 3 or any(shift.status != 'active' for _, shift in rows):
        raise ValueError('请先补齐目标排班日及前后相邻日期的有效排班')
    cards = (await db.execute(select(PunchRecord).where(
        PunchRecord.employee_id == employee.id, PunchRecord.work_date.in_(dates),
        PunchRecord.effective()))).scalars().all()
    groups = {offset: [card for card in cards if card.work_date == day + timedelta(days=offset)]
              for offset in (-1, 0, 1)}
    if both and groups[0]:
        raise ValueError('该排班已有有效打卡，请只申请缺少的一侧')
    original = None
    if correcting:
        same_side = [card for card in groups[0] if card.punch_type == detail['punch_type']]
        if len(same_side) != 1 or len(groups[0]) > 2:
            raise ValueError('无法唯一核对要更正的原卡，请联系 HR')
        original = same_side[0]
        batch = await db.get(AttendanceImportBatch, original.import_batch_id) if original.import_batch_id else None
        if (original.manually_corrected or original.source_system in (SOURCE, 'manual')
                or not batch or not batch.authenticated_device or batch.source_system != original.source_system):
            raise ValueError('只支持更正通过认证的设备原卡，请联系 HR 核对来源')
        if original.punch_minute == value and (not history or original.occurred_at is None
                                               or original.occurred_at == instants[original.punch_type]):
            raise ValueError('更正时刻与原卡相同，请核对')
        groups[0].remove(original)
    elif not both:
        if any(card.punch_type == detail['punch_type'] for card in groups[0]):
            raise ValueError('目标排班已有同侧打卡，请联系 HR 核对原卡')
        if len(groups[0]) != 1:
            raise ValueError('两侧都缺卡时，请使用同时补两张卡的申请或联系 HR 核对')
    verified_target_order = False
    if history:
        kept = context_for_day(history, groups[0], day)
        instants.update({card.punch_type: kept.records[card.id][0] for card in groups[0]})
        if instants.keys() >= {'punch_in', 'punch_out'}:
            elapsed = instants['punch_out'] - instants['punch_in']
            if not timedelta(0) < elapsed <= timedelta(days=1):
                raise ValueError('实际下班时刻必须晚于上班时刻，且同一排班不能超过 24 小时。')
            verified_target_order = True
    additions = [PunchRow(day, side, (d-day).days*1440+clock_minute, employee_id=employee.id,
                          source_system=SOURCE) for d, clock_minute, side in requested]
    schedule = {(employee.id,d): raw for d,raw in rows}
    actual_shift = await for_schedule(db, schedule,
        proposed=((employee.id,day), original.id if original else None, additions))
    shifts = {(d-day).days: actual_shift(employee.id,d) for d in dates}
    spans = day_assignment.schedule_spans(shifts)
    for actual_date, clock_minute, punch_type in requested:
        punch_minute = (actual_date - day).days * 1440 + clock_minute
        if not any(start <= punch_minute <= end for start, end in spans[0]):
            raise ValueError('实际打卡时间不在指定排班的起止范围内')
        if rule.work_time_only and not any(
                seg.kind == 'work' and seg.start_minute <= punch_minute <= seg.end_minute
                for seg in shifts[0].segments):
            raise ValueError('实际打卡时间不在指定排班的工作时段内')
        if any(start <= punch_minute <= end for offset in (-1, 1) for start, end in spans[offset]):
            raise ValueError('实际打卡时间也落入相邻班次，不能自动补卡')
        if any(offset * 1440 + card.punch_minute == punch_minute
               for offset in (-1, 1) for card in groups[offset]):
            raise ValueError('同一实际时刻已有相邻日期的打卡，请联系 HR 核对')
        groups[0].append(SimpleNamespace(punch_type=punch_type, punch_minute=punch_minute))
    day_assignment.punch_frames(groups, verified_target_order=verified_target_order)
    count_start, count_end = monthly_count_window(day, rule.monthly_limit_start_day)
    approved = (await db.execute(select(PunchRecord.work_date).where(
        PunchRecord.employee_id == employee.id, PunchRecord.source_system == SOURCE,
        PunchRecord.work_date >= count_start, PunchRecord.work_date < count_end))).scalars().all()
    if (rule.daily_limit and approved.count(day) + len(requested) > rule.daily_limit
            or rule.monthly_limit and len(approved) + len(requested) > rule.monthly_limit):
        raise ValueError('该排班日或计次周期已达到补卡次数上限')
    return {
        'work_date': str(day), 'actual_date': str(actual), 'minute': value,
        **({'actual_times': times} if history else {}),
        **({'out_minute': (requested[1][0] - day).days * 1440 + requested[1][1]} if both else {}),
        **({'original_punch_id': original.id, 'original_minute': original.punch_minute,
            'original_hash': original.content_hash} if original else {}),
        'version_id': version.id, 'version_digest': version.digest, 'event_id': event.id,
        'rule_id': rule.id, 'rule_revision': rule.updated_at.isoformat(),
        **({'period': period_basis} if period_basis is not None else {}),
        'shift_digest': digest([spans, sorted((str(d), shift.id) for d, shift in rows),
                               [(seg.start_minute, seg.end_minute, seg.kind) for seg in shifts[0].segments]]),
        'cards_digest': digest(sorted([c.id, str(c.work_date), c.punch_type, c.punch_minute,
                                       c.content_hash, c.manually_corrected] for c in cards)),
        **({'cards_time_digest': digest(sorted([
            card.id, card.occurred_at.isoformat() if card.occurred_at else None,
            card.group_timezone_history_id, card.source_time_policy_id, card.source_time_raw,
            card.source_utc_offset_minutes, card.local_timezone,
        ] for card in cards))} if history else {}),
    }


async def verified_request(db, inst):
    await lock_sources(db)
    form = inst.form_snapshot or {}
    meta = form.get('_request') or {}
    try:
        source = str(UUID(meta['source_id']))
        owner = meta['owner_employee_id']
        detail = normalize_detail('makeup', {k: v for k, v in form.items()
                                             if k not in RESERVED and not k.startswith('_')})
        if (meta.get('version') != 1 or type(owner) is not int
                or owner != form.get('applicant_employee_id')
                or inst.business_id != f'myreq-{source}'
                or not inst.idempotency_key.startswith(('myreq:v1:', 'myreq:legacy:'))
                or payload_hash('makeup', form.get('title'), detail, owner)
                != meta.get('last_payload_hash', meta.get('payload_hash'))):
            raise ValueError('原补卡申请来源或内容无法核对')
        user = (await db.execute(select(User).where(User.id == inst.applicant_id).with_for_update()
                                 .execution_options(populate_existing=True))).scalar_one_or_none()
        employee = (await db.execute(select(Employee).where(Employee.id == owner).with_for_update()
                                     .execution_options(populate_existing=True))).scalar_one_or_none()
        if (not user or user.status != 'active' or user.employee_id != owner
                or not employee or employee.status not in ('active', 'probation')):
            raise ValueError('员工或申请账号资料已变化，请联系HR核对')
        return source, employee, detail
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        raise CompletionError(f'补卡申请无法核对：{exc}') from exc


async def capture_target(db, inst):
    if inst.business_type != 'makeup' or not (inst.form_snapshot or {}).get('work_date'):
        return
    _, employee, detail = await verified_request(db, inst)
    try:
        basis = await target(db, inst, detail, employee)
    except (ValueError, TypeError, KeyError) as exc:
        raise CompletionError(str(exc)) from exc
    inst.form_snapshot = dict(inst.form_snapshot, _makeup_target=basis)


async def complete_makeup(db, inst):
    form = inst.form_snapshot or {}
    basis = form.get('_makeup_target')
    if not basis or not form.get('work_date'):
        raise CompletionError('原补卡申请缺少明确的排班日期或核对依据，请由HR核对后重新发起')
    source, employee, detail = await verified_request(db, inst)
    expected = digest([employee.id, detail, basis])
    try:
        specs = punch_specs(source, detail, basis)
    except (KeyError, TypeError) as exc:
        raise CompletionError('原补卡核对依据不完整，请联系 HR') from exc
    prior = await stored_cards(db, specs)
    if prior:
        verified_cards(prior, specs, form.get('_makeup_result'), employee.id, basis, expected)
        return prior[source]
    from app.services.attendance_locks import protect
    day = date.fromisoformat(detail['work_date'])
    await protect(db, [employee.id], day, day, neighbors=True)
    if inst.status != 'pending' or form.get('_makeup_result'):
        raise CompletionError('原补卡生效结果无法核对，不自动补写历史')
    if not basis.get('actual_times') and await timezone_record_for_schedule(db, employee.id, day):
        raise CompletionError('原申请没有可核对的时区和实际时刻。请驳回并请员工核对原打卡日期、时间后重新提交。')
    if 'out_date' in detail or detail.get('correct_existing'):
        decisions = (await db.execute(select(FlowActionLog.action, FlowActionLog.actor_id).where(
            FlowActionLog.instance_id == inst.id, FlowActionLog.node_instance_id.is_not(None),
            FlowActionLog.action.in_(('approve', 'reject')),
        ).order_by(FlowActionLog.id.desc()))).all()
        for action, actor in decisions:
            if action == 'reject':
                break
            if actor != inst.applicant_id:
                break
        else:
            action = None
        if action != 'approve' or actor == inst.applicant_id:
            raise CompletionError('这类申请须由申请人以外的审批人确认，请联系 HR 核对审批流程')
    try:
        current = await target(db, inst, detail, employee)
    except (ValueError, TypeError, KeyError) as exc:
        raise CompletionError(str(exc)) from exc
    if current != basis:
        raise CompletionError('补卡方案、考勤周期、排班或打卡资料已变化，请驳回后重新核对')
    records = {}
    for external_id, (result_key, punch_type, punch_minute) in specs.items():
        records[result_key] = PunchRecord(
            employee_id=employee.id, work_date=date.fromisoformat(basis['work_date']),
            punch_type=punch_type, punch_minute=punch_minute, source_system=SOURCE,
            external_id=external_id, content_hash=expected, manually_corrected=True,
            remark='审批通过更正打卡' if detail.get('correct_existing') else '审批通过补卡',
            **record_fields(basis.get('actual_times', {}).get(punch_type)))
    db.add_all(records.values())
    await db.flush()
    if detail.get('correct_existing'):
        original = await db.get(PunchRecord, basis['original_punch_id'], with_for_update=True)
        original.replacement_punch_id = records['punch_id'].id
    inst.form_snapshot = dict(form, _makeup_result={key: row.id for key, row in records.items()})
    return records['punch_id']


def punch_specs(source, detail, basis):
    specs = {source: ('punch_id', detail['punch_type'], basis['minute'])}
    if 'out_date' in detail:
        specs[f'{source}:out'] = ('out_punch_id', 'punch_out', basis['out_minute'])
    return specs


async def stored_cards(db, specs):
    rows = (await db.execute(select(PunchRecord).where(
        PunchRecord.source_system == SOURCE, PunchRecord.external_id.in_(specs)
    ).execution_options(populate_existing=True))).scalars()
    return {row.external_id: row for row in rows}


def verified_cards(rows, specs, result, employee_id, basis, expected):
    if rows.keys() != specs.keys() or not isinstance(result, dict):
        raise CompletionError('原补卡生效记录与打卡不一致，请联系 HR 核对')
    for external_id, (result_key, punch_type, punch_minute) in specs.items():
        row = rows[external_id]
        actual = record_fields(basis.get('actual_times', {}).get(punch_type))
        if (not row.manually_corrected or result.get(result_key) != row.id
                or any(getattr(row, field) != value for field, value in actual.items())
                or (actual and (row.source_time_policy_id is not None or row.import_batch_id is not None))
                or (row.employee_id, str(row.work_date), row.punch_type, row.punch_minute, row.content_hash)
                != (employee_id, basis['work_date'], punch_type, punch_minute, expected)):
            raise CompletionError('原补卡生效记录与打卡不一致，请联系 HR 核对')


async def require_unlocked_period(db, employee):
    periods = (await db.execute(select(AttendancePeriod).where(
        AttendancePeriod.status == 'active', AttendancePeriod.locked.is_(True)))).scalars()
    for period in periods:
        excluded = json.loads(period.exclude_employee_ids or '[]')
        if employee.id not in excluded and (scoped(period, employee) or period.is_default):
            raise ValueError('员工有适用的考勤周期处于锁定状态，请联系HR核对')


async def revoke_makeup(db, row, actor, reason):
    from app.services.attendance_locks import protect
    await protect(db, [row.employee_id], row.work_date, row.work_date, neighbors=True)
    if row.source_system != SOURCE or not row.manually_corrected:
        raise CompletionError('该打卡不是可撤销的审批补卡')
    source_id = row.external_id.removesuffix(':out')
    inst = (await db.execute(select(FlowInstance).where(
        FlowInstance.business_id == f'myreq-{source_id}',
        FlowInstance.business_type == 'makeup', FlowInstance.status == 'approved')
        .execution_options(populate_existing=True))).scalars().all()
    if len(inst) != 1:
        raise CompletionError('原补卡审批无法唯一核对')
    form = inst[0].form_snapshot or {}
    basis = form.get('_makeup_target')
    result = form.get('_makeup_result')
    if not isinstance(basis, dict) or not isinstance(result, dict):
        raise CompletionError('原补卡生效记录与打卡不一致')
    # 撤销核对已批准时的归属依据，不依赖申请人仍在职或账号仍启用。
    try:
        meta = form['_request']
        source = str(UUID(meta['source_id']))
        detail = normalize_detail('makeup', {k: v for k, v in form.items()
                                             if k not in RESERVED and not k.startswith('_')})
        if (meta['version'] != 1 or source != source_id
                or meta['owner_employee_id'] != row.employee_id
                or form.get('applicant_employee_id') != row.employee_id
                or payload_hash('makeup', form.get('title'), detail, row.employee_id)
                != meta.get('last_payload_hash', meta.get('payload_hash'))):
            raise ValueError('原补卡生效记录与打卡不一致')
        specs = punch_specs(source, detail, basis)
        records = await stored_cards(db, specs)
        if row.external_id not in specs:
            raise ValueError('原补卡生效记录与打卡不一致')
        verified_cards(records, specs, result, row.employee_id, basis, digest([row.employee_id, detail, basis]))
        if row.makeup_revocation is not None:
            if all(card.makeup_revocation == row.makeup_revocation for card in records.values()):
                return True
            raise ValueError('同单补卡的撤销记录不一致，请联系 HR 核对')
        if any(card.makeup_revocation is not None for card in records.values()):
            raise ValueError('同单补卡的撤销记录不一致，请联系 HR 核对')
        employee = await db.get(Employee, row.employee_id, populate_existing=True)
        if employee is None:
            raise ValueError('原补卡员工资料无法核对')
        await require_unlocked_period(db, employee)
        if detail.get('correct_existing'):
            original = await db.get(PunchRecord, basis['original_punch_id'], with_for_update=True)
            if (original is None or original.replacement_punch_id != row.id or original.manually_corrected
                    or original.makeup_revocation is not None
                    or (original.employee_id, original.work_date, original.punch_type,
                        original.punch_minute, original.content_hash)
                    != (row.employee_id, row.work_date, row.punch_type,
                        basis['original_minute'], basis['original_hash'])):
                raise ValueError('原设备卡与更正生效记录不一致，请联系 HR 核对')
            other = await db.scalar(select(PunchRecord.id).where(
                PunchRecord.employee_id == row.employee_id, PunchRecord.work_date == row.work_date,
                PunchRecord.punch_type == row.punch_type, PunchRecord.id != row.id, PunchRecord.effective(),
            ).limit(1))
            if other is not None:
                raise ValueError('同侧已新增打卡，恢复原卡前请由 HR 核对')
            original.replacement_punch_id = None
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        raise CompletionError(str(exc)) from exc
    revocation = {'actor_id': actor, 'reason': reason, 'at': datetime.now(timezone.utc).isoformat()}
    for card in records.values():
        card.makeup_revocation = revocation
    await db.flush()
    return False
