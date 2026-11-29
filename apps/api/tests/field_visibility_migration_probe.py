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
    assert stage in {'before','after'}
    assert get_settings().DATABASE_URL.rsplit('/',1)[-1].startswith('isolated')
    engine=get_engine()
    async with engine.begin() as db:
        await db.execute(text("SET LOCAL TIME ZONE 'UTC'"))
        if stage=='before':
            assert await db.scalar(text('SELECT version_num FROM alembic_version'))=='0050_piecework_sources'
            await db.execute(text('CREATE TABLE field_visibility_probe (key text PRIMARY KEY, payload jsonb NOT NULL)'))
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
        else:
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
    await engine.dispose()


if __name__=='__main__':asyncio.run(main(sys.argv[1]))
