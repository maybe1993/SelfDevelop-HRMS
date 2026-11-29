"""两个经办基于同一旧表单更正时，后提交者必须先重新核对。"""
import pytest
from tests.test_hs02_sessions import accounts
from tests.test_payroll_transactions import payroll_transactions
from tests.test_piecework import piecework_state, payload, submit, counts, line


@pytest.mark.asyncio
async def test_stale_piecework_form_cannot_replace_another_new_submission(piecework_state):
    s = piecework_state
    first = await submit(s)
    newer = payload(s, rows=[line('2')])
    newer['entries'][0]['expected_version_id'] = first
    assert (await s.admin.post('/api/v1/payroll/piecework/batches', json=newer)).status_code == 201
    before = await counts(s)
    stale = payload(s, rows=[line('9')])
    stale['entries'][0]['expected_version_id'] = first
    response = await s.admin.post('/api/v1/payroll/piecework/batches', json=stale)
    assert response.status_code == 409, '旧表单覆盖了另一经办的新提交：'+str(response.status_code)
    assert await counts(s) == before


@pytest.mark.asyncio
async def test_piecework_catalog_has_chinese_field_and_requires_payroll_read(piecework_state):
    s = piecework_state
    response = await s.admin.get('/api/v1/payroll/variable-catalog')
    assert response.status_code == 200, response.text
    entries = [item for group in response.json() for item in group['items']
               if item['code'] == 'piecework_pay']
    assert entries == [dict(code='piecework_pay', label='计件资料_已审核计件金额', name='已审核计件金额')]
    # 计件经办权限不等于工资方案读取权限。
    assert (await s.worker.get('/api/v1/payroll/variable-catalog')).status_code == 403
    validation = await s.admin.post(f'/api/v1/payroll/schemes/{s.schemes[0]}/validate', json={})
    assert validation.status_code == 200 and validation.json()['valid'] is True, validation.text
