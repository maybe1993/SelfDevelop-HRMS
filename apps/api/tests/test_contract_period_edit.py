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


@pytest.mark.asyncio
async def test_direct_changes_show_before_and_after_only_within_role_scope(contract_directory_reads):
    from tests.test_contract_directory_read_real_role import directory_reader

    s = contract_directory_reads
    endpoint = f'/api/v1/hr/contracts/{s.cd_contracts[0]}'
    history = endpoint + '/history'
    assert (await s.a.get(history)).json()['total'] == 0
    for patch in [{'remark': 'HR内部核对说明'}, {'contract_type': 'open_ended'}]:
        assert (await s.a.put(endpoint, json=patch)).status_code == 200
    assert (await s.a.put(endpoint, json={'contract_type': 'fixed_term'})).status_code == 404
    restored = {'contract_type': 'fixed_term', 'end_date': s.cd_end}
    for _ in range(2):
        assert (await s.a.put(endpoint, json=restored)).status_code == 200
    page = (await s.a.get(history, params={'page_size': 1})).json()
    assert page['total'] == 3 and len(page['items']) == 1
    latest = page['items'][0]
    assert latest['source'] == 'manual' and latest['operation'] == 'amend'
    assert latest['before_terms']['end_date'] is None and latest['after_terms']['end_date'] == s.cd_end
    assert latest['after_terms']['remark'] == 'HR内部核对说明'
    previous = (await s.a.get(history, params={'page_size': 1, 'page': 2})).json()['items'][0]
    assert previous['before_terms']['end_date'] == s.cd_end and previous['after_terms']['end_date'] is None

    limited = await directory_reader(s, 'hidden_personal_fields')
    directory = await limited.get('/api/v1/hr/contracts', params={'keyword': s.cd_prefix})
    assert directory.status_code == 200 and 'HR内部核对说明' not in directory.text
    masked = next(r for r in directory.json()['items'] if r['id'] == s.cd_contracts[0])
    assert masked['remark'] == '***'
    read = await limited.get(history)
    assert read.status_code == 200 and 'HR内部核对说明' not in read.text
    assert read.json()['items'][0]['after_terms']['remark'] == '***'
    scoped = await directory_reader(s, 'self')
    assert (await scoped.get(history)).status_code == 200
    assert (await scoped.get(f'/api/v1/hr/contracts/{s.cd_contracts[1]}/history')).status_code == 404
    no_read = await directory_reader(s, 'no_function')
    assert (await no_read.get(history)).status_code == 403
