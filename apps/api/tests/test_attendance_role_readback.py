"""独立服务器用普通考勤角色核对已保存的回执和调班抄送。"""
from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select

from app.models.approval import FlowInstance
from app.models.attendance import AttendanceImportBatch, PunchRecord
from app.models.punch_file import PunchFile
from tests.rbac_client import patch_role, patch_user
from tests.test_approval_canvas_runtime import canvas, end, review
from tests.test_contract_directory_read_real_role import accounts, contract_directory_reads  # noqa: F401
from tests.test_flow_inbox import INBOX, detail, inbox, send
from tests.test_insurance_piecework_visibility import role_login
from tests.test_punch_files import ROOT as PUNCH_FILES
from tests.test_schedule_change_approval import BASE, change, enable, ok, payload, pending, read  # noqa: F401


@pytest.mark.asyncio
async def test_punch_file_owner_receipt_follows_current_department(contract_directory_reads):
    s = contract_directory_reads
    file_id = str(uuid4())
    url = f'{PUNCH_FILES}/{file_id}'
    batch_key = f'file-{file_id}'
    external_id = f'role-check-{file_id}'
    ok(await patch_role(s.a, s.rid, {'data_scope_type': 'dept'}))
    importer = await role_login(s, ['attendance:import'], {})
    try:
        opened = ok(await importer.post(PUNCH_FILES, json={
            'client_file_id': file_id, 'file_sha256': 'a' * 64, 'mapping_sha256': 'b' * 64, 'total_rows': 1,
        }))
        assert opened['state'] == 'uploading'
        ok(await importer.put(f'{url}/chunks/1', json={'rows': [{'row_number': 2, 'record': {
            'external_id': external_id, 'employee_no': f'{s.cd_prefix}-E0', 'work_date': date.today().isoformat(),
            'punch_minute': '09:00', 'punch_type': 'punch_in',
        }}]}))
        assert ok(await importer.post(f'{url}/precheck'))['state'] == 'ready'
        receipt = ok(await importer.post(f'{url}/confirm'))
        assert receipt['state'] == 'completed' and receipt['report']['success_rows'] == 1
        assert ok(await importer.get(url)) == receipt
        assert (await s.a.get(url)).status_code == 404

        ok(await patch_user(s.a, s.uid, {'employee_id': s.cd_people[1]}))
        moved, response = await s.login()
        ok(response)
        assert (await moved.get(url)).status_code == 404
        assert (await moved.post(f'{url}/confirm')).status_code == 404
        async with s.factory() as db:
            count = await db.scalar(select(func.count()).select_from(PunchRecord).where(
                PunchRecord.employee_id == s.cd_people[0], PunchRecord.external_id == external_id))
            assert count == 1
            batch = await db.scalar(select(AttendanceImportBatch).where(
                AttendanceImportBatch.client_batch_no == batch_key))
            assert batch.batch_no == receipt['report']['batch_no'] and batch.success_rows == 1
    finally:
        async with s.factory() as db:
            await db.execute(delete(PunchFile).where(PunchFile.id == file_id))
            await db.execute(delete(PunchRecord).where(PunchRecord.external_id == external_id))
            await db.execute(delete(AttendanceImportBatch).where(AttendanceImportBatch.client_batch_no == batch_key))
            await db.commit()


@pytest.mark.asyncio
async def test_schedule_copy_respects_recipient_step_fields_and_current_department(change):
    s = change
    await enable(s)
    definition = canvas(send('copy', 'cc_or', s.uid, fields=['work_date', 'old_shift_name']),
                        review('review', s.aid), end('end'))
    ok(await s.a.put(f'/api/v1/flow/templates/{s.flow}', json={'definition': definition}))
    ok(await s.a.post(f'/api/v1/flow/templates/{s.flow}/publish', json={}))
    instance_id = ok(await s.a.post(f'{BASE}/change-requests', json=payload(s)), 201)['instance_id']
    assert await pending(s, instance_id)
    assert (await read(s))['shift_id'] == s.old

    ok(await patch_role(s.a, s.rid, {'data_scope_type': 'dept'}))
    granted = {'flow:view_other_sensitive': {'approval': 'visible'}}
    recipient = await role_login(s, ['portal:access'], granted)
    [row] = await inbox(recipient)
    assert row['kind'] == 'copy' and row['business_type'] == 'schedule_change'
    receipt_id = row['id']
    assert {item['key']: item['value'] for item in (await detail(recipient, receipt_id))['fields']} == {
        'work_date': s.day, 'old_shift_name': '演示白班',
    }
    assert (await s.a.get(f'{INBOX}/{receipt_id}')).status_code == 404
    assert ok(await recipient.post(f'{INBOX}/{receipt_id}/read'))['is_read']

    restricted = await role_login(s, ['portal:access'], {})
    assert (await detail(restricted, receipt_id))['fields'] == []
    await role_login(s, ['portal:access'], granted)
    ok(await patch_user(s.a, s.uid, {'employee_id': s.cd_people[1]}))
    moved, response = await s.login()
    ok(response)
    receipt = await detail(moved, receipt_id)
    assert receipt['fields'] == [] and receipt['is_read']
    async with s.factory() as db:
        assert (await db.get(FlowInstance, instance_id)).status == 'pending'
