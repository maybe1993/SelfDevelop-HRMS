"""人员通过正常登录核对分项生效月、资料缺项与后续办理。"""
from decimal import Decimal

import pytest
from sqlalchemy import delete

from app.models.insurance import SiPolicyRate
from tests.test_hs02_sessions import accounts
from tests.test_personnel_field_visibility import personnel_state
from tests.test_enrollment_period_registration import registration
from tests.test_insurance_piecework_visibility import role_login
from tests.test_insurance_monthly_admin import HR, active, monthly_changes, stop, submit, view


@pytest.mark.asyncio
async def test_fund_stop_and_later_social_enrollment_explain_each_month_to_hr_and_owner(monthly_changes):
    s = monthly_changes
    await submit(s, '2027-01', active(s, 'hf', '6500'))
    await submit(s, '2027-02', stop('hf'))
    await submit(s, '2027-03', active(s, 'si', '5000'))
    first = await view(s, '2027-01')
    middle = await view(s, '2027-02')
    last = await view(s, '2027-03')
    assert '缺少' in first['coverage']['si']['review_message']
    assert 'review_message' not in first['coverage']['hf']
    assert middle['coverage']['hf']['status'] == 'stopped'
    assert '缺少' in middle['coverage']['si']['review_message']
    assert all('review_message' not in g for g in last['coverage'].values())
    worker = await role_login(s, ['portal:access'], {})
    for month, si, hf in [('2027-01', None, '65'), ('2027-02', None, '0'), ('2027-03', '250', '0')]:
        result = await worker.get('/api/v1/my/insurance-coverage',params={'effective_month':month})
        assert result.status_code == 200
        row = result.json()
        if si is None:
            assert row['si_employee'] is None and '缺少' in row['coverage']['si']['review_message']
        else:
            assert Decimal(row['si_employee']) == Decimal(si)
        assert Decimal(row['hf_employee']) == Decimal(hf)
        assert all('declared_base' not in g and 'change_id' not in g for g in row['coverage'].values())
        assert 'HR 核对参保办理' not in str(row)
    assert (await worker.get(HR,params={'employee_id':s.other_eid,'effective_month':'2027-02'})).status_code == 403


@pytest.mark.asyncio
async def test_registered_but_incomplete_rate_only_marks_affected_group(monthly_changes):
    s = monthly_changes
    await submit(s,'2027-02',active(s,'si','5000'),active(s,'hf','7000'))
    # 合成一条旧的政策缺项记录，保留公积金的完整资料。
    async with s.factory() as db:
        await db.execute(delete(SiPolicyRate).where(SiPolicyRate.policy_id == s.test_policy,
                                                   SiPolicyRate.kind == 'medical'))
        await db.commit()
    hr = (await view(s,'2027-02'))['coverage']
    assert hr['si']['status'] == 'active' and hr['si']['review_message']
    assert 'review_message' not in hr['hf']
    worker = await role_login(s,['portal:access'],{})
    response = await worker.get('/api/v1/my/insurance-coverage',params={'effective_month':'2027-02'})
    assert response.status_code == 200
    row = response.json()
    assert row['coverage']['si']['review_message'] == hr['si']['review_message']
    assert row['si_employee'] is None and Decimal(row['hf_employee']) == 70
    assert 'review_message' not in row['coverage']['hf']
