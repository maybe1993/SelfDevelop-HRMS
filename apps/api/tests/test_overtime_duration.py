"""New duration methods exercised with trusted requests, daily rows, and a period cap."""
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, select

from app.models.approval import OvertimeApprovalEffect
from app.models.attendance import AttendanceSpecial, DailyAttendance, PunchRecord
from app.models.system import Employee
from app.services import overtime_cap_preview, overtime_duration
from app.services.attendance_calc import PunchRow
from app.services.attendance_rules import AttendanceResult
from app.services.overtime_execution import apply
from tests.test_attendance_freshness import basis
from tests.test_day_policies import night_cards, prepare
from tests.test_hs01_extension import expanded
from tests.test_hs01_scope import sample
from tests.test_overtime_execution import day, version
from tests.test_overtime_intervals import SHIFT, approved

DAY = date(2026, 10, 20)
MODES = (overtime_duration.APPROVAL_ONLY, overtime_duration.SHORTER)


@pytest.mark.parametrize('mode,expected_raw', [(MODES[0], 170), (MODES[1], 115)])
def test_independent_work_and_rest_exclusion_union_and_one_round(mode, expected_raw):
    snapshot = version(judge_mode=mode, need_approval=True, max_minutes_per_day=85)
    snapshot.id, snapshot.version = 1, 1
    result = AttendanceResult(DAY, 'DAY', 'work')
    punches = [PunchRow(DAY, 'punch_in', 500), PunchRow(DAY, 'punch_out', 1155)]
    records = [dict(instance_id=i, record_id=i, status='approved', start_minute=a, end_minute=b)
               for i, (a,b) in enumerate([(480, 800), (510, 540), (1100, 1200), (1160, 1210)], 1)]
    proof = apply(result, punches, SHIFT, [(snapshot, SimpleNamespace(id=1, action='enabled'))], {}, 1, DAY,
                  {(1, DAY): dict(records=records, errors=[])})
    assert proof['approval_intervals'] == [[480, 540], [1100, 1210]]
    assert proof['approval_minutes'] == 170
    assert proof['raw_minutes'] == expected_raw
    assert result.workday_ot_minutes == 60
    assert 'accepted_intervals' not in proof
    if mode == MODES[1]:
        assert proof['punch_intervals'] == [[500, 540], [1080, 1155]]
    else:
        assert 'punch_intervals' not in proof


def test_cap_cannot_ignore_approved_source_missing_from_daily_evidence():
    mode = MODES[0]
    snapshot = version(judge_mode=mode, need_approval=True).snapshot
    basis = dict(policy=overtime_duration.POLICIES[mode], judge_mode=mode, approval_intervals=[],
                 approval_minutes=0, raw_minutes=0, source_records=[])
    with pytest.raises(ValueError, match='来源不完整'):
        overtime_cap_preview.duration_basis_intervals(basis, snapshot, DAY, {1: {'instance_id':1}})


@pytest.mark.asyncio
@pytest.mark.parametrize('approved', [(DAY, mode) for mode in MODES], indirect=True)
async def test_real_approvals_report_separate_sources_and_cap_union(approved, request):
    s = approved
    mode = request.node.callspec.params['approved'][1]
    pending = await s.create('20:00','22:00','2',approve=False)
    assert (await s.recalc()).status_code == 200
    assert (await day(s)).workday_ot_minutes == 0
    first = await s.create('20:00','22:00','2')
    second = await s.create('21:00','23:00','2')
    if mode == MODES[0]:
        await s.db.execute(delete(PunchRecord).where(PunchRecord.employee_id == s.eid, PunchRecord.work_date == DAY))
        await s.db.commit()
    response = await s.recalc()
    assert response.status_code == 200, response.text
    row = await day(s)
    proof = row.overtime_basis
    assert proof['approval_intervals'] == [[1200, 1380]]
    assert {item['instance_id'] for item in proof['source_records']} == {first, second}
    assert proof['approval_minutes'] == 180
    assert proof['effective_minutes'] == (180 if mode == MODES[0] else 60)
    employee = await s.db.get(Employee, s.eid)
    report = await overtime_cap_preview.evaluate(s.db, {s.eid: employee}, DAY, DAY, 240)
    item = report['items'][0]
    assert item['application_minutes'] == 180 and item['total_minutes'] == (180 if mode == MODES[0] else 257), item
    assert item['actual_minutes'] == (0 if mode == MODES[0] else 77)
    assert item['status'] == ('within_preview' if mode == MODES[0] else 'exceeded')
    assert {ref['instance_id'] for ref in item['application_refs']} == {pending, first, second}
    overlap = await s.create('19:00','20:00','1')
    assert (await s.recalc()).status_code == 200
    report = await overtime_cap_preview.evaluate(s.db, {s.eid: employee}, DAY, DAY, 300)
    item = report['items'][0]
    assert item['application_minutes'] == 240 and item['total_minutes'] == (240 if mode == MODES[0] else 300), item
    assert item['overlap_minutes'] == (0 if mode == MODES[0] else 17)
    for iid in (first, second, overlap):
        record = await s.db.scalar(select(AttendanceSpecial).where(AttendanceSpecial.approval_instance_id == iid))
        reply = await s.client.post(f'/api/v1/attendance/overtime-records/{record.id}/cancel', json={'reason':'隔离核对取消'})
        assert reply.status_code == 200, reply.text
    assert (await s.calc()).status_code == 409
    assert (await s.recalc()).status_code == 200
    assert (await day(s)).workday_ot_minutes == 0


@pytest.mark.asyncio
@pytest.mark.parametrize('approved', [(DAY, mode) for mode in MODES], indirect=True)
async def test_invalid_receipt_leaves_daily_untouched(approved):
    s = approved
    assert (await s.recalc()).status_code == 200
    old = await day(s)
    before = (old.overtime_basis, old.input_signature, old.calculated_at)
    iid = await s.create()
    effect = await s.db.get(OvertimeApprovalEffect, iid)
    effect.payload_hash = '0' * 64
    await s.db.commit()
    response = await s.recalc()
    assert response.status_code == 404, response.text
    current = await day(s)
    assert (current.overtime_basis, current.input_signature, current.calculated_at) == before


@pytest.mark.asyncio
@pytest.mark.parametrize('approved', [(DAY, MODES[1])], indirect=True)
async def test_single_punch_leaves_period_limit_for_review(approved):
    s = approved
    await s.create()
    await s.db.execute(delete(PunchRecord).where(PunchRecord.employee_id == s.eid, PunchRecord.work_date == DAY,
                                                PunchRecord.punch_type == 'punch_out'))
    await s.db.commit()
    response = await s.recalc()
    assert response.status_code == 200, response.text
    row = await day(s)
    assert row.workday_ot_minutes == 0 and row.overtime_basis['punch_incomplete'] is True
    employee = await s.db.get(Employee, s.eid)
    report = await overtime_cap_preview.evaluate(s.db, {s.eid: employee}, DAY, DAY, 240)
    item = report['items'][0]
    assert item['total_minutes'] is None and item['status'] == 'needs_review', item
    assert item['application_minutes'] == 120
    assert any('打卡无法完整配对' in issue for issue in item['issues'])


@pytest.mark.asyncio
@pytest.mark.parametrize('approved', [(DAY, mode) for mode in MODES], indirect=True)
async def test_overnight_duration_retains_start_day_and_skips_tail(approved, request):
    s = approved
    mode = request.node.callspec.params['approved'][1]
    await night_cards(s)
    ownership = await prepare(s)
    await s.create('22:00','02:00','4')
    response = await s.recalc()
    assert response.status_code == 200, response.text
    entry = await day(s)
    assert entry.workday_ot_minutes == 240
    assert entry.overtime_basis['ownership']['version_id'] == ownership['id']
    assert entry.overtime_basis['approval_intervals'] == [[1320, 1560]]
    following = await s.db.scalar(select(DailyAttendance).where(
        DailyAttendance.employee_id == s.eid, DailyAttendance.work_date == DAY + timedelta(days=1)))
    assert following.workday_ot_minutes == 0
    employee = await s.db.get(Employee, s.eid)
    report = await overtime_cap_preview.evaluate(s.db, {s.eid: employee}, DAY, DAY, 480)
    item = report['items'][0]
    assert item['total_minutes'] == (240 if mode == MODES[0] else 480), item
    assert item['overlap_minutes'] == (0 if mode == MODES[0] else 240)
