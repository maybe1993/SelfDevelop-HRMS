"""在 09917403 的服务器独立演示库补查原件办理权限的单项差别。"""
import pytest
from sqlalchemy import func, select

from app.models.contract_attachment import ContractAttachment, ContractAttachmentDownload
from tests.test_contract_attachments import (
    accounts, contract_directory_reads, documents, FILE_UPLOAD, FULL, HR_PERMISSIONS, png, role_login,
)


@pytest.mark.asyncio
@pytest.mark.parametrize('missing', ['employee:read', 'employee:write', FILE_UPLOAD])
async def test_hr_has_all_other_file_permissions(documents, missing):
    s = documents
    url = f'/api/v1/hr/contracts/{s.cd_contracts[0]}/attachments'
    authorized = await role_login(s, HR_PERMISSIONS, FULL)
    original = png(81)
    saved = await authorized.post(url, files={'file': ('演示签署合同.png', original, 'image/png')})
    assert saved.status_code == 201, saved.text
    identifier = saved.json()['id']

    granted = [code for code in HR_PERMISSIONS if code != missing]
    hr = await role_login(s, granted, FULL)
    current = await hr.get('/api/v1/auth/me')
    assert current.status_code == 200 and not current.json()['is_super']
    listing = await hr.get(url)
    download = await hr.get(f'{url}/{identifier}/download')
    if missing == 'employee:read':
        assert listing.status_code == download.status_code == 403
        assert '演示签署合同.png' not in listing.text and download.content != original
    else:
        assert listing.status_code == 200 and listing.json()['items'] == [saved.json()]
        assert download.status_code == 200 and download.content == original
    denied = await hr.post(url, files={'file': ('演示新增合同.png', png(83), 'image/png')})
    assert denied.status_code == 403
    async with s.factory() as db:
        total = await db.scalar(select(func.count()).select_from(ContractAttachment).where(
            ContractAttachment.contract_id == s.cd_contracts[0]))
        read_count = await db.scalar(select(func.count()).select_from(ContractAttachmentDownload)
            .join(ContractAttachment).where(ContractAttachment.contract_id == s.cd_contracts[0]))
    assert total == 1 and read_count == (0 if missing == 'employee:read' else 1)


@pytest.mark.asyncio
async def test_employee_needs_portal_to_view_own_originals_list(documents):
    s = documents
    employee = await role_login(s, ['employee:read'], {})
    me = (await employee.get('/api/v1/auth/me')).json()
    assert not me['is_super'] and me['employee_id'] == s.cd_people[0]
    result = await employee.get(f'/api/v1/my/contracts/{s.cd_contracts[0]}/attachments')
    assert result.status_code == 403
