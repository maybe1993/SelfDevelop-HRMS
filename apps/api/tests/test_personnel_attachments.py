"""Real sessions and isolated files for HR and owner visibility checks."""
import asyncio
from copy import deepcopy
from hashlib import sha256
from uuid import UUID

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.personnel_attachment import PersonnelAttachment, PersonnelAttachmentDownload
from tests.rbac_client import patch_role
from tests.test_contract_directory_read_real_role import accounts, contract_directory_reads
from tests.test_insurance_piecework_visibility import role_login
from tests.test_leave_proof_application import png

READ = 'employee:personnel_attachment_read'
UPLOAD = 'employee:personnel_attachment_upload'
HR = ['employee:read', 'employee:write', READ, UPLOAD]
FULL = {key: {'personnel': 'visible'} for key in (
    'employee:view_identity', 'employee:view_contact', 'employee:view_dates', 'employee:view_other_sensitive',
)}
OWN = '/api/v1/my/personnel-attachments'


@pytest_asyncio.fixture
async def personnel_documents(contract_directory_reads):
    s = contract_directory_reads
    yield s
    async with s.factory.begin() as db:
        items = select(PersonnelAttachment.id).where(PersonnelAttachment.employee_id.in_(s.cd_people))
        await db.execute(delete(PersonnelAttachmentDownload).where(PersonnelAttachmentDownload.attachment_id.in_(items)))
        await db.execute(delete(PersonnelAttachment).where(PersonnelAttachment.employee_id.in_(s.cd_people)))


def path(employee_id):
    return f'/api/v1/hr/employees/{employee_id}/attachments'


async def upload(client, employee, name, content, visibility=None):
    options = {} if visibility is None else {'data': {'visible_to_employee': visibility}}
    return await client.post(path(employee), files={'file':(name, content, 'image/png')}, **options)


def saved(response):
    assert response.status_code == 201, response.text
    return response.json()


def link(endpoint, item):
    return f"{endpoint}/{item['id']}/download"


@pytest.mark.asyncio
async def test_default_private_explicit_sharing_name_and_bytes_stay_with_owner(personnel_documents):
    s = personnel_documents
    employee, other = s.cd_people
    manager = await role_login(s, HR, FULL)
    content = png(68)
    private = saved(await upload(manager, employee, '仅档案办理.png', png(67)))
    public = saved(await upload(manager, employee, '给本人查看.png', content, 'true'))
    foreign = saved(await upload(manager, other, '他人已分享材料.png', png(69), 'true'))
    assert private['visible_to_employee'] is False and public['visible_to_employee'] is True
    assert (await manager.get(path(employee))).json()['items'] == [private, public]
    assert (await manager.get(link(path(employee),private))).content == png(67)
    assert (await manager.get(link(path(employee),foreign))).status_code == 404
    async with s.factory.begin() as db:
        # Externally created records lacking a visibility choice also retain the private default.
        db.add(PersonnelAttachment(employee_id=employee, uploaded_by=s.aid, filename='默认保密旧记录.png',
                                   media_type='image/png', size_bytes=len(content), sha256=sha256(content).hexdigest(), content=content))
    employee_client = await role_login(s, ['portal:access'], {})
    response = await employee_client.get(OWN, params={'employee_id':other})
    assert response.status_code == 200 and 'no-store' in response.headers['cache-control']
    assert response.json()['items'] == [{k:v for k,v in public.items() if k != 'visible_to_employee'}]
    assert (await employee_client.get(link(OWN,private))).status_code == 404
    assert (await employee_client.get(link(OWN,foreign))).status_code == 404
    assert (await employee_client.get(path(employee))).status_code == 403
    result = await employee_client.get(link(OWN,public))
    assert result.content == content and result.headers['content-type'] == 'image/png'
    assert result.headers['content-disposition'].startswith('attachment;') and 'no-store' in result.headers['cache-control']
    async with s.factory() as db:
        docs = (await db.scalars(select(PersonnelAttachment).where(PersonnelAttachment.employee_id == employee))).all()
        assert len(docs) == 3 and not next(item.visible_to_employee for item in docs if item.filename == '默认保密旧记录.png')
        logs = (await db.scalars(select(PersonnelAttachmentDownload).where(
            PersonnelAttachmentDownload.attachment_id.in_([item.id for item in docs])).order_by(PersonnelAttachmentDownload.id))).all()
        assert [item.access_as for item in logs] == ['hr', 'employee']
        assert all(item.user_id == s.uid for item in logs)


@pytest.mark.asyncio
async def test_department_hr_lists_roster_and_saves_attachment_in_own_scope(personnel_documents):
    s = personnel_documents
    employee, other = s.cd_people
    assert (await patch_role(s.a, s.rid, {'data_scope_type': 'dept'})).status_code == 200
    clerk = await role_login(s, HR, FULL)
    roster = await clerk.get('/api/v1/hr/roster', params={'keyword': s.cd_prefix})
    assert roster.status_code == 200
    visible_ids = {row['id'] for row in roster.json()['items']}
    assert employee in visible_ids and other not in visible_ids
    assert (await clerk.get(f'/api/v1/hr/employees/{employee}')).status_code == 200
    assert (await clerk.get(path(employee))).json()['items'] == []

    content = png(73)
    item = saved(await upload(clerk, employee, '部门档案材料.png', content))
    assert item['visible_to_employee'] is False
    observer, login = await s.login()
    assert login.status_code == 200 and observer.cookies.get('session_id') != clerk.cookies.get('session_id')
    assert (await observer.get(path(employee))).json()['items'] == [item]
    download = await observer.get(link(path(employee), item))
    assert download.status_code == 200 and download.content == content


@pytest.mark.asyncio
async def test_retry_serializes_and_cannot_change_employee_visibility(personnel_documents):
    s = personnel_documents
    manager = await role_login(s, HR, FULL)
    employee = s.cd_people[0]
    content = png(70)
    first, retry = await asyncio.gather(upload(manager, employee, '重试材料.png', content),
                                        upload(manager, employee, '重试材料.png', content, 'false'))
    assert sorted([first.status_code,retry.status_code]) == [200,201]
    assert first.json() == retry.json() and not first.json()['visible_to_employee']
    conflict = await upload(manager, employee, '重试材料.png', content, 'true')
    assert conflict.status_code == 409 and conflict.json()['code'] == 'PERSONNEL_FILE_ALREADY_SAVED'
    bad_visibility = await upload(manager, employee, '不清楚的选择.png', content, 'yes')
    assert bad_visibility.status_code == 422
    wrong_file = await upload(manager, employee, '坏的材料.png', b'invalid')
    assert wrong_file.status_code == 422
    result = await manager.get(path(employee))
    assert result.json()['items'] == [first.json()]


@pytest.mark.asyncio
@pytest.mark.parametrize('restriction', ['contract_only', 'masked', 'no_other_sensitive', 'read_only', 'other_department'])
async def test_hr_permissions_prevent_metadata_bytes_and_upload_by_scope(personnel_documents, restriction):
    s = personnel_documents
    employee, other = s.cd_people
    manager = await role_login(s, HR, FULL)
    item = saved(await upload(manager, other, '保密档案名称.png', png(71), 'true'))
    codes = HR.copy()
    policy = deepcopy(FULL)
    target = other
    if restriction == 'contract_only':
        codes = ['employee:read','employee:write','employee:contract_attachment_read','employee:contract_attachment_upload']
    elif restriction == 'masked':
        policy['employee:view_identity']['personnel'] = 'masked'
    elif restriction == 'no_other_sensitive':
        del policy['employee:view_other_sensitive']
    elif restriction == 'read_only':
        codes = ['employee:read', READ]
    else:
        assert (await patch_role(s.a,s.rid,{'data_scope_type':'dept'})).status_code == 200
    reader = await role_login(s, codes, policy)
    results = [await reader.get(path(target)), await reader.get(link(path(target),item)),
               await upload(reader, target, '另一份材料.png', png(72))]
    expected = [200,200,403] if restriction == 'read_only' else [404]*3 if restriction == 'other_department' else [403]*3
    assert [response.status_code for response in results] == expected
    if restriction != 'read_only':
        assert all('保密档案名称' not in response.text for response in results)
    async with s.factory() as db:
        rows = (await db.scalars(select(PersonnelAttachment).where(PersonnelAttachment.employee_id == target))).all()
        assert len(rows) == 1 and rows[0].id == UUID(item['id'])
        logs = (await db.scalars(select(PersonnelAttachmentDownload).where(PersonnelAttachmentDownload.attachment_id == rows[0].id))).all()
        assert len(logs) == int(restriction == 'read_only')
