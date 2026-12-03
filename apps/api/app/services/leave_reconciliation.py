"""旧账由HR明确核对；不根据旧单天数猜测跨年分摊或自动补扣。"""
import hashlib
import json
from datetime import date
from decimal import Decimal, InvalidOperation
from sqlalchemy import select
from app.models.attendance import LeaveQuota, LeaveRecord, LeaveUsage, LeaveQuotaReview
from app.services.leave_usage import LeaveUsageError, lock_employee
from app.models.system import User


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


async def history(db, quota):
    rows = (await db.execute(select(LeaveRecord).outerjoin(
        LeaveUsage, LeaveUsage.leave_record_id == LeaveRecord.id).where(
        LeaveRecord.employee_id == quota.employee_id, LeaveRecord.leave_type == quota.leave_type,
        LeaveRecord.status == 'approved', LeaveRecord.start_date <= date(quota.year, 12, 31),
        LeaveRecord.end_date >= date(quota.year, 1, 1), LeaveUsage.id.is_(None)
    ).order_by(LeaveRecord.id))).scalars().all()
    items = [{'id': r.id, 'start_date': str(r.start_date), 'end_date': str(r.end_date),
              'start_minute': r.start_minute, 'end_minute': r.end_minute,
              'recorded_days': str(Decimal(str(r.leave_days)).normalize()), 'status': r.status}
             for r in rows]
    latest = (await db.execute(select(LeaveQuotaReview).where(
        LeaveQuotaReview.quota_id == quota.id).order_by(LeaveQuotaReview.id.desc()).limit(1))).scalar_one_or_none()
    fingerprint = digest(items)
    return items, fingerprint, latest


async def require_review(db, quota):
    items, fingerprint, latest = await history(db, quota)
    if (latest and latest.history_fingerprint != fingerprint) or (items and latest is None):
        raise LeaveUsageError('该年度历史请假尚未核对或已变化，请先由HR重新核对旧账，暂不能新增占用')


async def preview(db, quota):
    items, fingerprint, latest = await history(db, quota)
    usages = (await db.execute(select(LeaveUsage).where(
        LeaveUsage.employee_id == quota.employee_id, LeaveUsage.leave_type == quota.leave_type,
        LeaveUsage.state.in_(('used', 'reserved'))))).scalars().all()
    managed = {'used': Decimal(0), 'reserved': Decimal(0)}
    for u in usages:
        managed[u.state] += Decimal(u.calculation.get('managed', {}).get(str(quota.year), '0'))
    from app.services.comp_leave_usage import settlement_adjustments
    adjustments = await settlement_adjustments(db, [quota.employee_id])
    managed['used'] += sum((Decimal(row.comp_allocations['managed'].get(str(quota.year), '0'))
                            for row in adjustments if row.comp_type == quota.leave_type and row.comp_allocations),
                           Decimal(0))
    current = {'granted_days': str(quota.granted_days), 'used_days': str(quota.used_days),
               'reserved_days': str(quota.reserved_days)}
    token = digest([quota.id, current, fingerprint, str(managed['used']), str(managed['reserved']), latest.id if latest else None])
    reviews = (await db.execute(select(LeaveQuotaReview).where(
        LeaveQuotaReview.quota_id == quota.id).order_by(LeaveQuotaReview.id.desc()).limit(20))).scalars().all()
    actors = dict((await db.execute(select(User.id, User.username).where(User.id.in_([r.actor_id for r in reviews])))).all())
    return {'quota_id': quota.id, 'employee_id': quota.employee_id, 'leave_type': quota.leave_type,
            'year': quota.year, **current, 'managed_used_days': str(managed['used']),
            'managed_reserved_days': str(managed['reserved']), 'records': items,
            'history_fingerprint': fingerprint, 'preview_token': token,
            'needs_review': bool((latest and latest.history_fingerprint != fingerprint) or (items and latest is None)),
            'last_confirmed_days': str(latest.historical_days) if latest else None,
            'reviews': [{'id': r.id, 'actor_id': r.actor_id, 'actor_name': actors.get(r.actor_id, str(r.actor_id)), 'created_at': r.created_at.isoformat(),
                         'historical_days': str(r.historical_days), 'before_used_days': r.evidence['before_used_days'],
                         'after_used_days': r.evidence['after_used_days'], 'reason': r.reason} for r in reviews]}


async def confirm(db, quota, token, amount, reason, actor_id):
    await lock_employee(db, quota.employee_id)
    await db.refresh(quota, with_for_update=True)
    reason = reason.strip()
    try:
        amount = Decimal(str(amount))
        if not amount.is_finite() or amount < 0 or amount > 366 or amount != amount.quantize(Decimal('.000001')):
            raise ValueError()
    except (ValueError, InvalidOperation):
        raise LeaveUsageError('历史已用天数请填写0到366之间、最多六位小数的有效数值')
    if not reason:
        raise LeaveUsageError('请填写核对依据，说明历史已用天数如何确认')
    # 同一个已成功确认的预览可安全重试；相同旧预览不能换金额或依据。
    previous = (await db.execute(select(LeaveQuotaReview).where(
        LeaveQuotaReview.quota_id == quota.id, LeaveQuotaReview.preview_token == token))).scalar_one_or_none()
    if previous:
        if previous.historical_days != amount or previous.reason != reason:
            raise LeaveUsageError('这次核对已保存，请重新查看最新资料后再调整')
        return {'id': previous.id, 'idempotent': True, 'message': '此前已保存核对结果，无需重复操作'}
    p = await preview(db, quota)
    if p['preview_token'] != token:
        raise LeaveUsageError('额度或请假资料已变化，请关闭后重新打开核对，原账未改动')
    if Decimal(p['managed_reserved_days']) != quota.reserved_days:
        raise LeaveUsageError('审批中预占与生效记录不一致，请联系管理员检查，原账未改动')
    total = Decimal(p['managed_used_days']) + amount
    if total + quota.reserved_days > quota.granted_days:
        raise LeaveUsageError('核对后的已用与审批中预占超过已发放额度，请先核实额度，原账未改动')
    evidence = {'records': p['records'], 'before_used_days': str(quota.used_days),
                'after_used_days': str(total), 'granted_days': str(quota.granted_days),
                'reserved_days': str(quota.reserved_days), 'managed_used_days': p['managed_used_days']}
    row = LeaveQuotaReview(quota_id=quota.id, actor_id=actor_id, historical_days=amount,
                          history_fingerprint=p['history_fingerprint'], preview_token=token,
                          reason=reason, evidence=evidence)
    quota.used_days = total
    db.add(row)
    await db.flush()
    return {'id': row.id, 'idempotent': False, 'message': '已保存历史额度核对结果；旧请假记录未改动'}
