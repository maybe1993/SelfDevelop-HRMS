"""合同变更只填一个日期时，也须按原有条款核对完整合同期限。"""
from datetime import date, timedelta

import pytest

from tests.test_contract_directory_read_real_role import accounts, contract_directory_reads, source_state


@pytest.mark.asyncio
async def test_change_only_start_keeps_original_when_after_current_end(contract_directory_reads):
    s = contract_directory_reads
    endpoint = f'/api/v1/hr/contracts/{s.cd_contracts[0]}'
    previous = await source_state(s)
    after_end = (date.fromisoformat(s.cd_end) + timedelta(days=1)).isoformat()
    rejected = await s.a.put(endpoint, json={'start_date': after_end})
    assert rejected.status_code == 404
    assert '合同到期日不能早于起始日' in rejected.text
    assert await source_state(s) == previous

    saved = await s.a.put(endpoint, json={'start_date': s.cd_end})
    assert saved.status_code == 200
    read = await s.a.get('/api/v1/hr/contracts', params={'keyword': s.cd_prefix})
    assert read.status_code == 200
    contract = next(row for row in read.json()['items'] if row['id'] == s.cd_contracts[0])
    assert contract['start_date'] == contract['end_date'] == s.cd_end
