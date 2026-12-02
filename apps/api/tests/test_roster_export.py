"""按人事专员的实际角色核对 Excel 内容和花名册翻页。"""
from io import BytesIO
import json
from time import perf_counter

from openpyxl import load_workbook
import pytest
from sqlalchemy import delete, insert, select

from app.models.hr import PersonnelProfile
from app.models.system import Employee
from tests.rbac_client import patch_role
from tests.test_contract_directory_read_real_role import contract_directory_reads
from tests.test_hs02_sessions import accounts
from tests.test_insurance_piecework_visibility import role_login

URL = '/api/v1/hr/roster'
PERMISSIONS = ['employee:read', 'employee:roster_export']


def records(response):
    assert response.status_code == 200, response.text[:120] if response.status_code != 200 else ''
    assert 'no-store' in response.headers['cache-control']
    book = load_workbook(BytesIO(response.content), read_only=True, data_only=False)
    try:
        sheet = book.active
        headers = next(sheet.values)
        # Excel 可省略行末的空白单元格，按表头宽度读回空白合同栏目。
        rows = sheet.iter_rows(min_row=2, max_col=len(headers), values_only=True)
        return [dict(zip(headers, row, strict=True)) for row in rows]
    finally:
        book.close()


@pytest.mark.asyncio
@pytest.mark.parametrize('perms', [['employee:read'], ['employee:roster_export']])
async def test_export_needs_both_role_permissions(contract_directory_reads, perms):
    s = contract_directory_reads
    user = await role_login(s, perms, {})
    assert (await user.get(URL + '/export')).status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['visible', 'hidden', 'masked'])
async def test_export_follows_role_scope_fields_and_filters(contract_directory_reads, mode):
    s = contract_directory_reads
    eid, _ = s.cd_people
    async with s.factory.begin() as db:
        profile = await db.scalar(select(PersonnelProfile).where(PersonnelProfile.employee_id == eid))
        if profile is None:
            profile = PersonnelProfile(employee_id=eid)
            db.add(profile)
        profile.phone = '13900000001'
        (await db.get(Employee, eid)).name = '=演示姓名'
    assert (await patch_role(s.a, s.rid, {'data_scope_type': 'dept'})).status_code == 200
    policy = {'employee:view_contact': {'personnel': mode},
              'employee:view_dates': {'personnel': 'hidden' if mode == 'masked' else mode}}
    hr = await role_login(s, PERMISSIONS, policy)
    response = await hr.get(URL + '/export')
    row, = records(response)
    page = (await hr.get(URL)).json()['items'][0]
    assert row['手机号'] == page['phone']
    assert row['入职日期'] == page['hire_date']
    assert (row['手机号'] == '13900000001') is (mode == 'visible')
    assert row['工号'] == page['employee_no'] and row['姓名'] == '=演示姓名'
    assert set(row) == {'工号','姓名','部门','状态','岗位','手机号','入职日期','司龄','最后工作日期','最后计薪日期','合同编号','合同到期日'}
    with BytesIO(response.content) as stream:
        book = load_workbook(stream, read_only=True)
        assert book.active['B2'].data_type == 's'
        book.close()
    for filters in [{'keyword': '没有这位演示员工'}, {'department_id': s.cd_departments[1]}, {'status': 'left'}]:
        assert records(await hr.get(URL + '/export', params=filters)) == []


@pytest.mark.asyncio
async def test_large_roster_pages_and_whole_filtered_workbook(contract_directory_reads):
    s = contract_directory_reads
    assert (await patch_role(s.a, s.rid, {'data_scope_type': 'dept'})).status_code == 200
    hr = await role_login(s, PERMISSIONS, {})
    dep = s.cd_departments[0]
    code = '00' + s.cd_prefix
    count = 5000
    try:
        async with s.factory.begin() as db:
            await db.execute(insert(Employee), [dict(employee_no=f'{code}{n:04d}', name='名册样例',
                    department_id=dep, status='active') for n in range(count)])
        times = []
        filters = {'keyword': code, 'department_id': dep, 'status': 'active'}
        for page in [1, 3, 250]:
            start = perf_counter()
            result = await hr.get(URL, params={**filters, 'page': page, 'page_size': 20})
            times.append(round(perf_counter() - start, 3))
            assert result.status_code == 200
            data = result.json()
            assert data['total'] == count and len(data['items']) == 20
            assert data['items'][0]['employee_no'] == f'{code}{(page - 1) * 20:04d}'
        start = perf_counter()
        rows = records(await hr.get(URL + '/export', params=filters))
        assert [row['工号'] for row in rows] == [f'{code}{n:04d}' for n in range(count)]
        print(json.dumps({'proof': 'ROSTER_5000', 'rows': count, 'page_seconds': times,
                          'export_and_read_seconds': round(perf_counter() - start, 3)}))
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(Employee).where(Employee.department_id == dep,
                                                   Employee.employee_no.startswith(code)))
