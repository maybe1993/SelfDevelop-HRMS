"""使用实际账号核对员工本人的合同原件和查阅记录。"""
from hashlib import sha256

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.contract_attachment import ContractAttachment, ContractAttachmentDownload
from app.models.hr import Contract
from tests.test_contract_directory_read_real_role import accounts, contract_directory_reads
from tests.test_insurance_piecework_visibility import role_login
from tests.test_leave_proof_application import png


@pytest_asyncio.fixture
async def documents(contract_directory_reads):
    s = contract_directory_reads
    yield s
    async with s.factory.begin() as db:
        ids = select(ContractAttachment.id).where(ContractAttachment.contract_id.in_(s.cd_contracts))
        await db.execute(delete(ContractAttachmentDownload).where(ContractAttachmentDownload.attachment_id.in_(ids)))
        await db.execute(delete(ContractAttachment).where(ContractAttachment.contract_id.in_(s.cd_contracts)))


@pytest.mark.asyncio
async def test_employee_original_only_for_current_person_and_matching_contract(documents):
    s = documents
    reader = await role_login(s, ['portal:access'], {})
    async with s.factory.begin() as db:
        docs = []
        for i, cid in enumerate(s.cd_contracts):
            content = png(70 + i)
            doc = ContractAttachment(contract_id=cid, employee_id=s.cd_people[i], uploaded_by=s.aid,
                filename=f'合成签署原件{i}.png', media_type='image/png', size_bytes=len(content),
                sha256=sha256(content).hexdigest(), content=content)
            db.add(doc)
            await db.flush()
            docs.append(str(doc.id))
            (await db.get(Contract, cid)).file_url = 'https://example.invalid/old-private-file'
    own, other = [f'/api/v1/my/contracts/{cid}/attachments' for cid in s.cd_contracts]
    result = await reader.get(own)
    assert result.status_code == 200
    assert result.json()['items'] == [{'id': docs[0], 'filename': '合成签署原件0.png', 'size_bytes': len(png(70))}]
    assert (await reader.get(other)).status_code == 404
    assert (await reader.get(f'{own}/{docs[1]}/download')).status_code == 404
    assert (await reader.get(f'{other}/{docs[1]}/download')).status_code == 404
    link = f'{own}/{docs[0]}/download'
    saved = await reader.get(link)
    assert saved.status_code == 200 and saved.content == png(70)
    assert saved.headers['content-type'] == 'image/png' and 'no-store' in saved.headers['cache-control']
    assert 'attachment' in saved.headers['content-disposition']
    async with s.factory() as db:
        record = (await db.scalars(select(ContractAttachmentDownload)
            .join(ContractAttachment).where(ContractAttachment.contract_id.in_(s.cd_contracts)))).one()
        assert record.user_id == s.uid and record.access_as == 'employee'
    without_portal = await role_login(s, ['employee:read'], {})
    assert (await without_portal.get(link)).status_code == 403


FILE_READ = 'employee:contract_attachment_read'
FILE_UPLOAD = 'employee:contract_attachment_upload'
HR_PERMISSIONS = ['employee:read', 'employee:write', FILE_READ, FILE_UPLOAD]
FULL = {'employee:view_identity': {'personnel': 'visible'}, 'employee:view_contact': {'personnel': 'visible'},
        'employee:view_dates': {'personnel': 'visible'}, 'payroll:view_amount': {'payroll': 'visible'}}


@pytest.mark.asyncio
async def test_hr_upload_read_and_employee_delivery_keep_original_and_history(documents):
    import asyncio
    from tests.rbac_client import patch_role

    s = documents
    assert (await patch_role(s.a, s.rid, {'data_scope_type': 'dept'})).status_code == 200
    hr = await role_login(s, HR_PERMISSIONS, FULL)
    own, other = [f'/api/v1/hr/contracts/{cid}/attachments' for cid in s.cd_contracts]
    first = png(81)
    payload = {'file': ('签署文件一.png', first, 'image/png')}
    assert (await hr.get(other)).status_code == 404
    assert (await hr.post(other, files=payload)).status_code == 404
    result = await asyncio.gather(hr.post(own, files=payload), hr.post(own, files=payload))
    assert sorted(r.status_code for r in result) == [200, 201], [r.text for r in result]
    item = result[0].json()
    assert result[1].json() == item
    assert item['size_bytes'] == len(first)
    second = await hr.post(own, files={'file': ('签署补充协议.png', png(82), 'image/png')})
    assert second.status_code == 201 and second.json()['id'] != item['id']
    assert (await hr.post(own, files={'file': ('损坏的扫描件.png', b'example', 'image/png')})).status_code == 422
    assert (await hr.get(own)).json()['items'] == [item, second.json()]
    download = '/'+item['id']+'/download'
    assert (await hr.get(own + download)).content == first
    assert (await hr.get(other + download)).status_code == 404
    reader = await role_login(s, ['employee:read', FILE_READ], FULL)
    assert (await reader.get(own + download)).content == first
    assert (await reader.post(own, files=payload)).status_code == 403
    employee = await role_login(s, ['portal:access'], {})
    own_portal = own.replace('/hr/', '/my/')
    assert (await employee.get(own_portal)).json()['items'] == [item, second.json()]
    assert (await employee.get(own_portal + download)).content == first
    async with s.factory() as db:
        docs = (await db.scalars(select(ContractAttachment).where(ContractAttachment.contract_id == s.cd_contracts[0]))).all()
        assert len(docs) == 2 and all(d.uploaded_by == s.uid for d in docs)
        logs = (await db.scalars(select(ContractAttachmentDownload).where(
            ContractAttachmentDownload.attachment_id.in_([d.id for d in docs])
        ).order_by(ContractAttachmentDownload.id))).all()
        assert [r.access_as for r in logs] == ['hr', 'hr', 'employee']
        assert all(r.user_id == s.uid for r in logs)


@pytest.mark.asyncio
@pytest.mark.parametrize('missing', [FILE_READ, 'employee:view_identity', 'employee:view_contact',
                                     'employee:view_dates', 'payroll:view_amount'])
async def test_hr_missing_any_full_permission_cannot_see_filename_or_bytes(documents, missing):
    from copy import deepcopy

    s = documents
    url = f'/api/v1/hr/contracts/{s.cd_contracts[0]}/attachments'
    allowed = await role_login(s, HR_PERMISSIONS, FULL)
    payload = {'file': ('单独授权人可见的原件.png', png(81), 'image/png')}
    prepared = await allowed.post(url, files=payload)
    assert prepared.status_code == 201, prepared.text
    policy, codes = deepcopy(FULL), HR_PERMISSIONS.copy()
    if missing == FILE_READ:
        codes.remove(missing)
    elif missing in ('employee:view_identity', 'employee:view_contact'):
        policy[missing]['personnel'] = 'masked'
    else:
        del policy[missing]
    restricted = await role_login(s, codes, policy)
    responses = [await restricted.get(url), await restricted.post(url, files=payload),
                 await restricted.get(url + '/' + prepared.json()['id'] + '/download')]
    for result in responses:
        assert result.status_code == 403
        assert '单独授权人可见的原件' not in result.text
    async with s.factory() as db:
        assert not await db.scalar(select(ContractAttachmentDownload.id).join(ContractAttachment)
                                   .where(ContractAttachment.contract_id == s.cd_contracts[0]))



@pytest.mark.asyncio
async def test_hr_can_upload_large_scan_and_employee_downloads_same_bytes(documents):
    import struct
    import zlib

    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))

    s = documents
    # 2000 x 1000 RGB 的合成扫描图，保留未压缩像素，实际文件超过 5 MB。
    pixels = (b'\0' + b'\xee\xed\xeb' * 2000) * 1000
    scan = (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 2000, 1000, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(pixels, level=0)) + chunk(b'IEND', b''))
    assert 5 * 1024 ** 2 < len(scan) < 16 * 1024 ** 2
    hr = await role_login(s, HR_PERMISSIONS, FULL)
    url = f'/api/v1/hr/contracts/{s.cd_contracts[0]}/attachments'
    saved = await hr.post(url, files={'file': ('大幅合成扫描件.png', scan, 'image/png')})
    assert saved.status_code == 201, saved.text
    too_large = await hr.post(url, files={'file': ('超过上限.png', b'x' * (16 * 1024 ** 2 + 1), 'image/png')})
    assert too_large.status_code == 413
    assert (await hr.get(url)).json()['items'] == [saved.json()]
    employee = await role_login(s, ['portal:access'], {})
    response = await employee.get(url.replace('/hr/', '/my/') + '/' + saved.json()['id'] + '/download')
    assert response.status_code == 200 and response.content == scan
