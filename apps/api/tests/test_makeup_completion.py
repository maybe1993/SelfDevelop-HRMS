"""双日期补卡只在可信审批最终通过后生成打卡。"""
from datetime import date

import pytest
from sqlalchemy import select

from app.models.approval import FlowInstance, FlowTemplate, FlowTemplateVersion
from app.models.attendance import AttendancePeriod, AttendanceShift, MakeupRule, PunchRecord, ShiftSchedule
from app.services.day_policy_rules import DEFAULTS
from app.services.makeup_completion import SOURCE, complete_makeup
from tests.test_approval_completion import act, completion
from tests.test_day_policies import BASE, enable
from tests.test_hs01_scope import sample
from tests.test_request_contract import requests_sample


@pytest.mark.asyncio
@pytest.mark.parametrize('change', [None, 'paused', 'existing_card', 'legacy', 'locked'])
async def test_approval_uses_explicit_target_and_preserves_existing_cards(completion, change):
    s = completion
    employee = s.people[0].id
    day = date(2026, 11, 2)
    template = (await s.db.execute(select(FlowTemplateVersion).join(
        FlowTemplate, FlowTemplateVersion.template_id == FlowTemplate.id).where(
        FlowTemplate.business_type == 'makeup'))).scalar_one()
    template.definition = {'nodes': [
        {'id': 'review', 'type': 'approval', 'approver_rule': {'type': 'specified_user', 'user_ids': [s.actor]}},
        {'id': 'end', 'type': 'end'}], 'config': {'auto_pass_same_person': False}}
    shift = (await s.db.execute(select(AttendanceShift).join(ShiftSchedule).where(
        ShiftSchedule.employee_id == employee, ShiftSchedule.work_date == day))).scalar_one()
    shift.start_minute, shift.end_minute, shift.end_day_offset = 1320, 360, 1
    shift.break_start_minute, shift.break_end_minute = 180, 210
    s.db.add(MakeupRule(name='合成缺卡规则', is_default=True, allowed_types='缺卡'))
    s.db.add(PunchRecord(employee_id=employee, work_date=day, punch_type='punch_in', punch_minute=1320,
                         source_system='synthetic', external_id='start', content_hash='a'*64))
    await s.db.commit()
    saved = await s.client.post(BASE, json=dict(
        DEFAULTS, name='合成排班日补卡', scenario='makeup', method='schedule_day', scope_type='employee',
        scope_values=[employee], effective_from=str(day), effective_to=str(day)))
    assert saved.status_code == 201, saved.text
    enabled = await enable(s, saved.json())
    assert enabled.status_code == 200, enabled.text
    body = s.body('makeup')
    body['detail'] = {'date': '2026-11-03', 'time': '06:00', 'punch_type': 'punch_out'}
    if change != 'legacy':
        body['detail']['work_date'] = str(day)
    response = await s.client.post('/api/v1/my/requests', json=body)
    assert response.status_code == 201 and response.json()['status'] == 'pending', response.text
    iid = response.json()['instance_id']
    if change == 'paused':
        stopped = await enable(s, enabled.json(), 'stopped')
        assert stopped.status_code == 200, stopped.text
    if change == 'existing_card':
        s.db.add(PunchRecord(employee_id=employee, work_date=day, punch_type='punch_out', punch_minute=1790,
                             source_system='synthetic', external_id='manual', content_hash='b'*64,
                             manually_corrected=True))
        await s.db.commit()
    if change == 'locked':
        s.db.add(AttendancePeriod(name='合成锁定周期', locked=True, scope_type='all'))
        await s.db.commit()
    assert not (await s.db.execute(select(PunchRecord).where(PunchRecord.source_system == SOURCE))).scalars().all()
    result = await act(s, iid)
    inst = await s.db.get(FlowInstance, iid, populate_existing=True)
    cards = (await s.db.execute(select(PunchRecord).order_by(PunchRecord.id))).scalars().all()
    if change:
        assert result.status_code == 409 and inst.status == 'pending', result.text
        assert [(r.punch_type, r.punch_minute) for r in cards] == (
            [('punch_in', 1320), ('punch_out', 1790)] if change == 'existing_card' else [('punch_in', 1320)])
        return
    assert result.status_code == 200 and inst.status == 'approved', result.text
    assert len(cards) == 2
    assert (cards[1].work_date, cards[1].punch_minute, cards[1].source_system, cards[1].manually_corrected) == (
        day, 1800, SOURCE, True)
    assert (await complete_makeup(s.db, inst)).id == cards[1].id
