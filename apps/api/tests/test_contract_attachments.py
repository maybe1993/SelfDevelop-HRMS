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
