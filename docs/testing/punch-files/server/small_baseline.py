"""服务器合成样本，记录旧版对空格工号的核对数。"""
import json
import pytest
from tests.test_hs02_sessions import accounts
from tests.test_punch_files import workplace, record, stored, ok

@pytest.mark.asyncio
async def test_observe_old_small_batch(workplace):
    s=workplace
    records=[record(s, n)['record'] for n in range(2)]
    records[0]['employee_no']='   '
    base='/api/v1/attendance/import'
    preview=ok(await s.hr.post(base+'/precheck', json=dict(records=records)))
    saved=ok(await s.hr.post(base+'/punches', json=dict(
        client_batch_no='file-'+s.file_id,source_system='browser_csv',mapping_version='v1',records=records)))
    counts=lambda report:[report[k] for k in ('total_rows','success_rows','duplicate_rows','failed_rows')]
    rows,batches=await stored(s)
    print('SMALL_IMPORT_OBSERVATION '+json.dumps(dict(preview=counts(preview),saved=counts(saved),rows=rows,batches=batches)))
    assert counts(preview)==[2,2,0,0] and counts(saved)==[2,1,0,0] and (rows,batches)==(1,1)
