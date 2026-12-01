"""正常经办操作先读原设置再提交；旧表单反例须自行保留旧凭据，不使用此辅助函数。"""

async def role_body(client, role_id, changes):
    response=await client.get('/api/v1/rbac/roles')
    assert response.status_code==200
    row=next(row for row in response.json() if row['id']==role_id)
    expected = {'expected_configuration_token': row['configuration_token']}
    if 'field_visibility' in changes:
        expected['expected_field_visibility'] = row['field_visibility']
    return {**expected, **changes}

async def assignment_body(client, changes):
    if 'role_ids' not in changes:return dict(changes)
    response=await client.get('/api/v1/rbac/roles');assert response.status_code==200
    roles={row['id']:row['configuration_token'] for row in response.json()}
    return {'expected_role_tokens':{rid:roles[rid] for rid in changes['role_ids'] if rid in roles},**changes}

async def user_body(client, user_id, changes):
    response=await client.get(f'/api/v1/rbac/users?user_id={user_id}')
    assert response.status_code==200 and response.json()['total']==1
    row=response.json()['items'][0]
    return {'expected_configuration_token':row['configuration_token'],**await assignment_body(client,changes)}

async def patch_role(client, role_id, changes):
    return await client.patch(f'/api/v1/rbac/roles/{role_id}',json=await role_body(client,role_id,changes))

async def patch_user(client, user_id, changes):
    return await client.patch(f'/api/v1/rbac/users/{user_id}',json=await user_body(client,user_id,changes))

async def grant_role(client, role_id, changes):
    return await client.post(f'/api/v1/rbac/roles/{role_id}/permissions',json=await role_body(client,role_id,changes))

async def post_account(client, path, changes):
    return await client.post(path,json=await assignment_body(client,changes))
