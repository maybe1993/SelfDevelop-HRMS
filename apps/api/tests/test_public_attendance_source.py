"""只在服务器执行：批准内容、取消与连续日期依据的无写入核对。"""
from copy import deepcopy
from dataclasses import FrozenInstanceError
from datetime import date, datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.services.public_attendance_source import validated, on_axis
from app.services.public_attendance_intervals import coverage
from app.services.public_outing_completion import values
from app.services.request_contract import normalize_detail, payload_hash


def source(kind='outing', *, legacy=False):
    detail = (dict(date='2026-11-02', start_time='09:00', end_time='10:00', destination='合成外出')
              if kind == 'outing' else dict(start_date='2026-11-02', end_date='2026-11-03', destination='合成出差'))
    if kind == 'business_trip' and not legacy:
        detail.update(time_mode='specified', start_time='22:00', end_time='02:00')
    detail = normalize_detail(kind, detail)
    sid = str(uuid4()); checksum = payload_hash(kind, '合成申请', detail, 3)
    instance = SimpleNamespace(id=7, business_type=kind, status='approved',
        business_id='myreq-'+sid, idempotency_key='myreq:v1:合成',
        form_snapshot=dict(detail, title='合成申请', applicant_employee_id=3,
            _request=dict(version=1, source_id=sid, owner_employee_id=3, payload_hash=checksum)))
    row = SimpleNamespace(id=9, status='approved', **values(kind, 3, 7, detail))
    effect = SimpleNamespace(instance_id=7, special_record_id=9, source_id=sid,
        payload_hash=checksum, detail=detail, cancelled_at=None, cancelled_by=None, cancel_reason=None)
    return row, effect, instance


def test_trusted_outing_is_immutable_and_does_not_fill_single_missing_card():
    row, effect, instance = source(); before = deepcopy([vars(x) for x in (row, effect, instance)])
    result = validated(row, effect, instance)
    assert on_axis(result, date(2026, 11, 2)) == [(540, 600)]
    c = coverage(work=[(540, 720), (780, 1080)], outings=on_axis(result, date(2026, 11, 2)))
    assert (c['actual_minutes'], c['unproved_minutes']) == (60, 420)
    assert before == [vars(x) for x in (row, effect, instance)]
    with pytest.raises(FrozenInstanceError):
        result.start_minute = 0


def test_continuous_trip_uses_explicit_schedule_date_without_folding_midnight():
    result = validated(*source('business_trip'))
    assert on_axis(result, date(2026, 11, 2)) == [(1320, 1560)]
    assert on_axis(result, date(2026, 11, 3)) == [(-120, 120)]
    c = coverage(work=[(1320, 1440), (1470, 1560)], trips=on_axis(result, date(2026, 11, 2)))
    assert c['actual_minutes'] == 210


def test_legacy_date_only_trip_never_becomes_all_day_attendance():
    with pytest.raises(ValueError, match='只有日期'):
        validated(*source('business_trip', legacy=True))


@pytest.mark.parametrize('field,value', [('status', 'pending'), ('status', 'rejected'), ('status', 'withdrawn')])
def test_only_final_approved_instance_is_accepted(field, value):
    row, effect, instance = source(); setattr(instance, field, value)
    with pytest.raises(ValueError, match='批准依据'):
        validated(row, effect, instance)


@pytest.mark.parametrize('target,field,value', [
    ('row', 'approval_instance_id', 8), ('row', 'employee_id', 4),
    ('row', 'start_minute', 541), ('row', 'destination', '被修改'),
    ('row', 'status', 'cancelled'), ('effect', 'special_record_id', 10),
    ('effect', 'instance_id', 8), ('effect', 'payload_hash', 'bad'),
    ('effect', 'source_id', str(uuid4())), ('instance', 'business_id', 'old'),
])
def test_changed_source_cannot_supply_attendance(target, field, value):
    row, effect, instance = source(); setattr(dict(row=row, effect=effect, instance=instance)[target], field, value)
    with pytest.raises(ValueError):
        validated(row, effect, instance)


def test_verified_cancellation_retains_sources_and_supplies_no_interval():
    row, effect, instance = source(); row.status = 'cancelled'
    effect.cancelled_at = datetime.now(timezone.utc); effect.cancelled_by = 1; effect.cancel_reason = '合成取消'
    before = deepcopy([vars(x) for x in (row, effect, instance)])
    assert validated(row, effect, instance) is None
    assert before == [vars(x) for x in (row, effect, instance)]


@pytest.mark.parametrize('actor,reason', [(None, '核对'), (True, '核对'), (0, '核对'), (1, ' ')])
def test_incomplete_cancellation_stops_instead_of_silently_ignoring(actor, reason):
    row, effect, instance = source(); row.status = 'cancelled'
    effect.cancelled_at = datetime.now(timezone.utc); effect.cancelled_by = actor; effect.cancel_reason = reason
    with pytest.raises(ValueError, match='取消记录不完整'):
        validated(row, effect, instance)


@pytest.mark.parametrize('field,value', [('cancelled_by', 1), ('cancel_reason', '未完成取消')])
def test_stray_cancellation_fields_are_not_treated_as_active_approval(field, value):
    row, effect, instance = source(); setattr(effect, field, value)
    with pytest.raises(ValueError, match='取消记录不一致'):
        validated(row, effect, instance)


@pytest.mark.parametrize('position', [0, 1, 2])
def test_missing_part_of_approval_proof_is_rejected(position):
    rows = list(source()); rows[position] = None
    with pytest.raises(ValueError, match='批准依据'):
        validated(*rows)
