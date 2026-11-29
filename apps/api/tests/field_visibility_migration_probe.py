"""仅由服务器独立迁移检查调用，不在正式资料上运行。"""
import asyncio
import hashlib
import json
import sys
from sqlalchemy import text
from app.core.db import get_engine
from app.core.config import get_settings


CASES = {
    'hr': (['employee:read'], False, 'active'),
    'flow': (['flow:read'], False, 'active'),
    'portal': (['portal:access'], False, 'active'),
    'pay': (['payroll:read'], False, 'active'),
    'si': (['insurance:read'], False, 'active'),
    'piece': (['payroll:piecework_review'], False, 'active'),
    'att': (['attendance:read'], False, 'active'),
    'disabled': (['employee:read'], False, 'disabled'),
    'super': ([], True, 'active'),
}


async def snapshot(db, baseline=None):
    names=(await db.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename<>'field_visibility_probe' ORDER BY tablename"))).scalars().all()
    result={}
    for name in names:
        assert name.replace('_','').isalnum()
        fields=(await db.execute(text("SELECT column_name FROM information_schema.columns WHERE table_schema='public' AND table_name=:n ORDER BY ordinal_position"),{'n':name})).scalars().all()
        if baseline:
            assert set(fields)-set(baseline[name]['fields'])==(
                {'field_visibility'} if name=='role' else {'session_version'} if name=='app_user' else set())
            fields=baseline[name]['fields']
        elif name=='app_user':
            fields=[f for f in fields if f!='session_version']
        args=','.join("'%s',t.\"%s\""%(f,f) for f in fields)
        rows=(await db.execute(text('SELECT jsonb_build_object('+args+')::text FROM "'+name+'" t'))).scalars().all()
        result[name]={'fields':fields,'count':len(rows),'sha256':hashlib.sha256('\n'.join(sorted(rows)).encode()).hexdigest()}
    return result


async def main(stage):
    assert stage in {'before','after','cleanup'}
    assert get_settings().DATABASE_URL.rsplit('/',1)[-1].startswith('isolated')
    engine=get_engine()
    async with engine.begin() as db:
        await db.execute(text("SET LOCAL TIME ZONE 'UTC'"))
        if stage=='before':
            assert await db.scalar(text('SELECT version_num FROM alembic_version'))=='0050_piecework_sources'
            await db.execute(text('CREATE TABLE field_visibility_probe (key text PRIMARY KEY, payload jsonb NOT NULL)'))
            original_permissions = list((await db.execute(text('SELECT id FROM permission ORDER BY id'))).scalars())
            await db.execute(text("INSERT INTO field_visibility_probe(key,payload) VALUES('permission_ids_before',CAST(:v AS JSONB))"),
                             {'v':json.dumps(original_permissions)})
            role_ids={}
            for name,(codes,superuser,status) in CASES.items():
                role_id=await db.scalar(text('''INSERT INTO role(code,name,is_super,data_scope_type,status)
                    VALUES(:c,:n,:s,'company',:state) RETURNING id'''),
                    {'c':'fv_probe_'+name,'n':'合成显示迁移_'+name,'s':superuser,'state':status})
                role_ids[name]=role_id
                for code in codes:
                    pid=await db.scalar(text('SELECT id FROM permission WHERE code=:c'),{'c':code})
                    if pid is None:
                        pid=await db.scalar(text('INSERT INTO permission(code,name,module) VALUES(:c,:c,\'probe\') RETURNING id'),{'c':code})
                    await db.execute(text('INSERT INTO role_permission(role_id,permission_id) VALUES(:r,:p)'),{'r':role_id,'p':pid})
            user_roles={name:[name] for name in CASES}
            user_roles['combined']=['hr','flow']
            for name,roles in user_roles.items():
                uid=await db.scalar(text('''INSERT INTO app_user(username,password_hash,status,must_change_password,session_version)
                    VALUES(:n,'synthetic-nonlogin-fixture','active',false,7) RETURNING id'''),{'n':'fv_probe_'+name})
                for role in roles:
                    await db.execute(text('INSERT INTO user_role(user_id,role_id) VALUES(:u,:r)'),{'u':uid,'r':role_ids[role]})
            baseline=await snapshot(db)
            await db.execute(text("INSERT INTO field_visibility_probe(key,payload) VALUES('baseline',CAST(:v AS JSONB))"),{'v':json.dumps(baseline)})
            print(json.dumps(dict(proof='FIELD_VISIBILITY_BEFORE_MIGRATION',original_tables=len(baseline),roles=9,users=10,synthetic_only=True)))
        elif stage == 'after':
            from app.services.field_visibility import legacy_policy, merge_policies
            assert await db.scalar(text('SELECT version_num FROM alembic_version'))=='0051_role_field_visibility'
            baseline=await db.scalar(text("SELECT payload FROM field_visibility_probe WHERE key='baseline'"))
            after=await snapshot(db,baseline)
            assert set(after)==set(baseline) and len(after)==106
            assert all(after[n]==baseline[n] for n in baseline if n!='alembic_version')
            rows=(await db.execute(text("SELECT code,field_visibility FROM role WHERE code LIKE 'fv_probe_%' ORDER BY code"))).all()
            assert len(rows)==9
            policies={}
            for code,policy in rows:
                name=code.removeprefix('fv_probe_');codes,superuser,_=CASES[name]
                assert policy==legacy_policy(codes,is_super=superuser)
                policies[name]=policy
            assert policies['hr']['employee:view_identity']=={'personnel':'masked'}
            assert policies['flow']['employee:view_identity']=={'approval':'visible'}
            assert policies['portal']['payroll:view_amount']=={'approval':'visible'}
            assert 'payroll:view_amount' not in policies['hr'] and policies['att']=={}
            combined=merge_policies([policies['hr'],policies['flow']])
            assert combined['employee:view_identity']=={'personnel':'masked','approval':'visible'}
            versions=(await db.execute(text("SELECT username,session_version FROM app_user WHERE username LIKE 'fv_probe_%'"))).all()
            assert len(versions)==10
            for name,version in versions:
                assert version==(7 if name in {'fv_probe_att','fv_probe_disabled'} else 8)
            print(json.dumps(dict(proof='FIELD_VISIBILITY_AFTER_MIGRATION',status='PASS',original_tables=106,
                unchanged_original_fields_except_migration_marker=105,session_version_checked_separately=True,
                changed_login_versions=8,unchanged_login_versions=2,multi_role_single_increment=True,
                identity_partial_not_upgraded=True,approval_visibility_not_copied_to_personnel=True,
                old_function_grants_scopes_passwords_and_business_rows_preserved=True,new_business_records_created=False)))
        else:
            # 必须在迁移核对通过后、任何功能检查开始前清理；不改应用或放宽断言。
            assert await db.scalar(text('SELECT version_num FROM alembic_version'))=='0051_role_field_visibility'
            roles=(await db.execute(text("SELECT id,code FROM role ORDER BY id"))).all()
            users=(await db.execute(text("SELECT id,username FROM app_user ORDER BY id"))).all()
            assert {code for _,code in roles} == {'fv_probe_'+name for name in CASES}
            assert {name for _,name in users} == {'fv_probe_'+name for name in [*CASES,'combined']}
            assert len(roles)==9 and len(users)==10
            original_permissions=await db.scalar(text("SELECT payload FROM field_visibility_probe WHERE key='permission_ids_before'"))
            assert isinstance(original_permissions,list)
            current_permissions=list((await db.execute(text('SELECT id FROM permission ORDER BY id'))).scalars())
            assert set(original_permissions)<=set(current_permissions)
            rids=[row[0] for row in roles];uids=[row[0] for row in users]
            await db.execute(text('DELETE FROM user_role WHERE user_id=ANY(:ids)'),{'ids':uids})
            await db.execute(text('DELETE FROM role_permission WHERE role_id=ANY(:ids)'),{'ids':rids})
            await db.execute(text('DELETE FROM app_user WHERE id=ANY(:ids)'),{'ids':uids})
            await db.execute(text('DELETE FROM role WHERE id=ANY(:ids)'),{'ids':rids})
            created_permissions=sorted(set(current_permissions)-set(original_permissions))
            if created_permissions:
                await db.execute(text('DELETE FROM permission WHERE id=ANY(:ids)'),{'ids':created_permissions})
            assert list((await db.execute(text('SELECT id FROM permission ORDER BY id'))).scalars())==original_permissions
            assert all(await db.scalar(text('SELECT count(*) FROM '+name))==0
                       for name in ['role','app_user','role_permission','user_role'])
            await db.execute(text('DROP TABLE field_visibility_probe'))
            print(json.dumps(dict(proof='FIELD_VISIBILITY_PROBE_CLEANED',status='PASS',
                roles_removed=9,users_removed=10,original_permission_rows_preserved=True,
                role_and_user_tables_empty_before_functional_tests=True,only_isolated_probe_rows_removed=True)))
    await engine.dispose()


if __name__=='__main__':asyncio.run(main(sys.argv[1]))
