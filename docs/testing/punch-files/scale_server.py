"""仅在服务器的独立测试库内用 pytest 运行。默认十万行，支持用环境选择二十万行。"""
import csv
import hashlib
import json
import os
from datetime import date, timedelta
from time import monotonic
from uuid import uuid4

import pytest
from sqlalchemy import Integer, cast, delete, func, insert, select

from app.models.attendance import AttendanceImportBatch, PunchRecord
from app.models.punch_file import PunchFile
from app.models.system import Employee
from tests.test_hs02_sessions import accounts
from tests.test_insurance_piecework_visibility import role_login
from tests.test_punch_files import ROOT, ok


@pytest.mark.asyncio
async def test_one_file(accounts, tmp_path):
    s = accounts
    total = int(os.environ.get('PUNCH_SCALE_ROWS', '100000'))
    assert total in (100000, 200000)
    file_id = str(uuid4())
    prefix = 'CAP' + file_id[:8]
    employee_numbers = [prefix + f'{n:05}' for n in range(5000)]
    s.a, login = await s.login(is_admin=True)
    assert login.status_code == 200
    hr = await role_login(s, ['attendance:import'], {})
    async with s.factory() as db:
        for start in range(0, len(employee_numbers), 1000):
            await db.execute(insert(Employee), [dict(employee_no=n, name='规模测试员工', status='active')
                                                for n in employee_numbers[start:start+1000]])
        await db.commit()
    keys = ['external_id','employee_no','work_date','punch_minute','punch_type']
    path = tmp_path / '演示打卡.csv'
    batch_id = None
    try:
        with path.open('w', encoding='utf-8-sig', newline='') as output:
            writer = csv.writer(output)
            writer.writerow(keys)
            for i in range(total):
                day = date(2026, 1, 1) + timedelta(days=i//10000)
                writer.writerow([f'{prefix}-{i}', employee_numbers[i//2 % 5000], day.isoformat(),
                                 '18:00' if i%2 else '09:00', 'punch_out' if i%2 else 'punch_in'])
        start_time = monotonic()
        with path.open('rb') as stream:
            file_hash = hashlib.file_digest(stream, 'sha256').hexdigest()
        url = f'{ROOT}/{file_id}'
        ok(await hr.post(ROOT, json=dict(client_file_id=file_id, file_sha256=file_hash, total_rows=total,
                                         mapping_sha256=hashlib.sha256(','.join(keys).encode()).hexdigest())))
        with path.open(encoding='utf-8-sig', newline='') as stream:
            reader = csv.DictReader(stream)
            rows = []
            for record in reader:
                rows.append(dict(row_number=reader.line_num, record=record))
                if len(rows) == 1000:
                    number = (reader.line_num-1)//1000
                    receipt = ok(await hr.put(f'{url}/chunks/{number}', json=dict(rows=rows)))
                    assert len(receipt['received_chunks']) == number
                    rows = []
            assert not rows
        uploaded = monotonic()
        preliminary = ok(await hr.post(url+'/precheck'))['report']
        assert preliminary['success_rows'] == total
        checked = monotonic()
        result = ok(await hr.post(url+'/confirm'))['report']
        assert ok(await hr.get(url))['report'] == result
        done = monotonic()
        assert ok(await hr.post(url+'/confirm'))['report'] == result
        replayed = monotonic()
        assert result['total_rows'] == result['success_rows'] == total
        assert result['duplicate_rows'] == result['failed_rows'] == 0
        async with s.factory() as db:
            batch_id = (await db.scalars(select(AttendanceImportBatch.id).where(
                AttendanceImportBatch.client_batch_no == 'file-' + file_id))).one()
            counts = (await db.execute(select(func.count(),func.count(func.distinct(PunchRecord.employee_id)),
                func.count(func.distinct(PunchRecord.work_date)),func.count(func.distinct(PunchRecord.external_id))
            ).where(PunchRecord.import_batch_id == batch_id))).one()
            assert tuple(counts) == (total, 5000, total//10000, total)
            number = cast(func.substr(PunchRecord.external_id, len(prefix)+2), Integer)
            query = select(PunchRecord.external_id, Employee.employee_no, PunchRecord.work_date,
                           PunchRecord.punch_minute, PunchRecord.punch_type).join(
                Employee, Employee.id == PunchRecord.employee_id).where(
                PunchRecord.import_batch_id == batch_id).order_by(number).execution_options(yield_per=1000)
            index = 0
            async for row in await db.stream(query):
                assert tuple(row) == (f'{prefix}-{index}', employee_numbers[index//2 % 5000],
                    date(2026,1,1) + timedelta(days=index//10000), 1080 if index%2 else 540,
                    'punch_out' if index%2 else 'punch_in')
                index += 1
            assert index == total
        timing = dict(total_rows=total, real_employee_count=5000, receipts=1, source_bytes=path.stat().st_size,
                      source_sha256=file_hash, uploaded_seconds=round(uploaded-start_time,2),
                      preview_seconds=round(checked-uploaded,2), confirm_and_receipt_seconds=round(done-checked,2),
                      elapsed_seconds=round(done-start_time,2), repeated_confirmation_seconds=round(replayed-done,2),
                      repeated_confirmation_same_receipt=True, each_record_matches_source=True,
                      browser=False, signed_device=False)
        print('PUNCH_FILE_SCALE '+json.dumps(timing), flush=True)
        if total == 100000:
            assert done - start_time < 300
    finally:
        async with s.factory() as db:
            if batch_id is not None:
                await db.execute(delete(PunchRecord).where(PunchRecord.import_batch_id == batch_id))
                await db.execute(delete(AttendanceImportBatch).where(AttendanceImportBatch.id == batch_id))
            await db.execute(delete(PunchFile).where(PunchFile.id == file_id))
            await db.execute(delete(Employee).where(Employee.employee_no.startswith(prefix)))
            await db.commit()
