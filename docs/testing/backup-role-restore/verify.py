"""只用新建的合成库核对数据库账号、所属人及授权恢复。输出仅为公开摘要。"""
import argparse
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import time
from datetime import datetime, timezone


def digest(data):
    return hashlib.sha256(data).hexdigest()


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def command(args, data=None, credentials=None, check=True):
    result = subprocess.run(args, input=data, capture_output=True,
                            env={**os.environ, **(credentials or {})}, timeout=240)
    if check and result.returncode:
        # 标准错误可能出现连接信息，不写入报告。
        raise RuntimeError(f'{args[0]} {args[1]} 退出 {result.returncode}')
    return result


def run(args):
    label = 'hrms.synthetic-role-restore=' + secrets.token_hex(12)
    network = 'synthetic-role-' + label.split('=')[1]
    roles = ['ops_owner', 'ops_reader', 'ops_writer', 'ops_source_admin']
    passwords = {role: secrets.token_hex(28) for role in roles}
    database = 'ops_synthetic'
    evidence = {'status': 'RUNNING', 'started_utc': datetime.now(timezone.utc).isoformat(),
                'commit': args.revision, 'migration_manifest_sha256': args.migration_digest,
                'api_image': args.api, 'postgres_image': args.postgres, 'checks': {}}
    checks = evidence['checks']
    containers = []
    network_id = None
    stage = '建立合成数据库'
    failure = None

    def start_database(suffix, admin):
        result = command(['docker', 'run', '-d', '--pull', 'never', '--label', label,
                          '--network', network, '--network-alias', suffix,
                          '--cpus', '0.50', '--memory', '384m', '--name', network + '-' + suffix,
                          '--tmpfs', '/var/lib/postgresql/data:rw,size=384m',
                          '-e', 'POSTGRES_USER=' + admin, '-e', 'POSTGRES_PASSWORD',
                          '-e', 'POSTGRES_INITDB_ARGS=--auth-host=scram-sha-256', args.postgres],
                         credentials={'POSTGRES_PASSWORD': passwords[admin]})
        cid = result.stdout.decode().strip()
        containers.append(cid)
        for _ in range(60):
            ready = command(['docker', 'exec', cid, 'pg_isready', '-h', '127.0.0.1',
                             '-U', admin, '-d', 'postgres'], check=False)
            if not ready.returncode:
                return cid
            time.sleep(1)
        raise RuntimeError('数据库未就绪')

    def pg(cid, role, program, options, data=None, check=True, password=None):
        return command(['docker', 'exec', '-i', '-e', 'PGPASSWORD', cid, program, '-h',
                        '127.0.0.1', '-U', role, *options], data,
                       {'PGPASSWORD': passwords[role] if password is None else password}, check)

    def sql(cid, role, query, db=database, check=True):
        return pg(cid, role, 'psql', ['-XqAt', '-v', 'ON_ERROR_STOP=1', '-v', 'VERBOSITY=verbose',
                                     '-d', db], query.encode(), check)

    def snapshot(cid, admin):
        queries = {
            'approved_roles': """SELECT rolname,rolsuper,rolinherit,rolcreaterole,rolcreatedb,rolcanlogin,
               rolreplication,rolbypassrls,rolconnlimit FROM pg_roles
               WHERE rolname IN ('ops_reader','ops_writer','ops_read_group','ops_owner') ORDER BY 1""",
            'role_membership': """SELECT r.rolname,m.rolname,a.admin_option,a.inherit_option,a.set_option
               FROM pg_auth_members a JOIN pg_roles r ON r.oid=a.roleid JOIN pg_roles m ON m.oid=a.member
               WHERE r.rolname='ops_read_group' ORDER BY 1,2""",
            'database_owner_acl': """SELECT pg_get_userbyid(datdba),datacl::text FROM pg_database
               WHERE datname=current_database()""",
            'schema_owner_acl': """SELECT pg_get_userbyid(nspowner),nspacl::text FROM pg_namespace
               WHERE nspname='public'""",
            'relation_owners_acls': """SELECT relname,relkind,pg_get_userbyid(relowner),relacl::text
               FROM pg_class WHERE relnamespace='public'::regnamespace AND relkind IN ('r','S')
               ORDER BY 1""",
            'business_records': """SELECT 'contract',to_jsonb(t)::text FROM contract t
                UNION ALL SELECT 'employee',to_jsonb(t)::text FROM employee t
                UNION ALL SELECT 'salary_profile',to_jsonb(t)::text FROM salary_profile t ORDER BY 1,2""",
        }
        return {key: sql(cid, admin, query).stdout for key, query in queries.items()}

    try:
        network_id = command(['docker', 'network', 'create', '--internal', '--label', label,
                              network]).stdout.decode().strip()
        src = start_database('source', 'ops_source_admin')
        dst = start_database('target', 'ops_source_admin')
        isolated = command(['docker', 'network', 'inspect', '--format', '{{.Internal}}', network_id])
        require(isolated.stdout.strip() == b'true', '网络没有隔离')
        require(all(command(['docker', 'port', cid]).stdout.strip() == b'' for cid in containers),
                '出现对外端口')
        checks['internal_network_without_published_ports'] = True
        stage = '建立测试账号与工资系统表'
        for role in roles[:3]:
            sql(src, 'ops_source_admin', f"CREATE ROLE {role} LOGIN PASSWORD '{passwords[role]}';", 'postgres')
        sql(src, 'ops_source_admin', """CREATE ROLE ops_read_group NOLOGIN;
            GRANT ops_read_group TO ops_reader,ops_writer;
            CREATE DATABASE ops_synthetic OWNER ops_owner;
            REVOKE ALL ON DATABASE ops_synthetic FROM PUBLIC;
            GRANT CONNECT ON DATABASE ops_synthetic TO ops_read_group;""", 'postgres')
        sql(src, 'ops_owner', """ALTER SCHEMA public OWNER TO ops_owner;
            REVOKE ALL ON SCHEMA public FROM PUBLIC; GRANT USAGE ON SCHEMA public TO ops_read_group;""")
        # 用 Git 中逐个文件算出的摘要核对服务器实际迁移目录。
        code = """from pathlib import Path
import hashlib
files=[Path('alembic.ini'),*(p for p in Path('alembic').rglob('*') if p.is_file() and '__pycache__' not in p.parts)]
lines=[str(p)+':'+hashlib.sha256(p.read_bytes()).hexdigest()+'\\n' for p in sorted(files,key=str)]
print(hashlib.sha256(''.join(lines).encode()).hexdigest(),len(lines))"""
        found = command(['docker', 'run', '--rm', '--network', 'none', '--pull', 'never',
                         '--label', label, '--entrypoint', 'python', args.api, '-c', code]).stdout.decode().split()
        require(found[0] == args.migration_digest, '镜像中的迁移文件与开发版不一致')
        checks['verified_migration_files'] = int(found[1])
        env = {'DATABASE_URL': f"postgresql+asyncpg://ops_owner:{passwords['ops_owner']}@source:5432/{database}",
               'REDIS_URL': 'redis://unused:6379/0', 'SECRET_KEY': secrets.token_hex(32),
               'CSRF_SECRET': secrets.token_hex(32)}
        command(['docker', 'run', '--rm', '--network', network, '--pull', 'never', '--label', label,
                 '--cpus', '0.50', '--memory', '384m', *sum((['-e', k] for k in env), []),
                 '--entrypoint', 'alembic', args.api, 'upgrade', '0068_salary_contract_basis'],
                credentials=env)
        version = sql(src, 'ops_owner', 'SELECT version_num FROM alembic_version').stdout.decode().strip()
        require(version == '0068_salary_contract_basis', '库版本不一致')
        evidence['revision'] = version
        stage = '登记三条合成业务资料和角色授予'
        sql(src, 'ops_owner', """INSERT INTO employee(employee_no,name) VALUES ('OPS-RESTORE','合成核对');
            INSERT INTO contract(employee_id,contract_no,start_date)
                SELECT id,'OPS-SYNTHETIC-1','2026-01-01' FROM employee WHERE employee_no='OPS-RESTORE';
            INSERT INTO salary_profile(employee_id,effective_from,monthly_salary)
                SELECT id,'2026-01-01',4000 FROM employee WHERE employee_no='OPS-RESTORE';
            GRANT SELECT ON TABLE contract TO ops_read_group;
            GRANT INSERT ON TABLE contract TO ops_writer;
            GRANT USAGE ON SEQUENCE contract_id_seq TO ops_writer;""")
        before = snapshot(src, 'ops_source_admin')
        require(len(before['business_records'].splitlines()) == 3, '合成资料数量不符')
        require(len(before['role_membership'].splitlines()) == 2, '会员角色数量不符')
        for cid, admin in ((src,'ops_source_admin'),(dst,'ops_source_admin')):
            failed = pg(cid, admin, 'psql', ['-XAt','-d','postgres','-c','SELECT 1'],
                        check=False, password=secrets.token_hex(24))
            require(failed.returncode and b'password authentication failed' in failed.stderr,
                    '数据库未实际校验登录口令')
        checks['both_clusters_require_passwords'] = True
        stage = '备份账号和数据库并恢复到新集群'
        require(sql(dst,'ops_source_admin',"""SELECT count(*) FROM pg_roles WHERE rolname LIKE 'ops_%'
             AND rolname <> 'ops_source_admin'""",'postgres').stdout.strip()==b'0','目标库已有测试角色')
        require(sql(dst,'ops_source_admin',"SELECT count(*) FROM pg_database WHERE datname='ops_synthetic'",
                    'postgres').stdout.strip()==b'0','目标实例已存在测试库')
        globals_sql = pg(src, 'ops_source_admin', 'pg_dumpall', ['--roles-only']).stdout
        backup = pg(src, 'ops_source_admin', 'pg_dump', ['-Fc', '-d', database]).stdout
        evidence['synthetic_archives'] = {'database_bytes': len(backup),'database_sha256': digest(backup),
                                          'roles_bytes': len(globals_sql),'roles_sha256': digest(globals_sql)}
        initial_admin = sql(dst, 'ops_source_admin',
                            "SELECT rolname FROM pg_roles WHERE oid=10 AND rolsuper", 'postgres')
        require(initial_admin.stdout.strip() == b'ops_source_admin', '新集群初始管理员不符')
        create_admin = b'CREATE ROLE ops_source_admin;'
        lines = globals_sql.splitlines(keepends=True)
        require(sum(line.strip() == create_admin for line in lines) == 1, '初始管理员创建语句不唯一')
        role_statements = b''.join(line for line in lines if line.strip() != create_admin)
        checks['one_preexisting_bootstrap_create_skipped'] = True
        role_restore = pg(dst, 'ops_source_admin', 'psql', ['-Xq', '-v','ON_ERROR_STOP=1',
                          '-v','VERBOSITY=verbose','-d','postgres'], role_statements, check=False)
        if role_restore.returncode:
            line = next((line for line in role_restore.stderr.decode().splitlines() if 'ERROR:' in line), '')
            # 账号名来自本脚本固定的合成样本，仅公开错误码和已知类别。
            code = re.search(r'ERROR:\s+([A-Z0-9]{5}):', line)
            category = next((s for s in ('does not exist','already exists','permission denied',
                             'must have admin option','no ADMIN option','not supported',
                             'unrecognized configuration parameter','syntax error') if s in line), '其他')
            classification = next((role for role in (*roles,'ops_read_group') if role in line), '其他')
            raise RuntimeError('账号恢复 ' + (code[1] if code else '无错误码') + ' / '+category+' / '+classification)
        pg(dst, 'ops_source_admin', 'pg_restore', ['--exit-on-error','--create','-d','postgres'], backup)
        del globals_sql, lines, role_statements, backup
        stage = '逐项核对恢复后的所有者、授权及资料'
        after = snapshot(dst, 'ops_source_admin')
        for key in before:
            require(after[key] == before[key], '恢复前后不一致 '+key)
            checks[key+'_matched'] = True
        checks['table_and_sequence_count'] = len(after['relation_owners_acls'].splitlines())
        checks['account_and_group_count'] = len(after['approved_roles'].splitlines())
        checks['synthetic_business_row_count'] = len(after['business_records'].splitlines())
        stage = '用还原后的原口令分别登录验证'
        for role in ['ops_reader','ops_writer']:
            result = sql(dst, role, 'SELECT current_user, count(*) FROM contract GROUP BY current_user').stdout
            require(result.strip() == (role+'|1').encode(), '恢复后的在岗角色不能读取合同')
            failed = sql(dst,role,'SELECT monthly_salary FROM salary_profile',check=False)
            require(failed.returncode and b'42501' in failed.stderr, '工资查询没有按原授权限制')
        checks['reader_writer_can_read_contract_with_original_credentials'] = True
        checks['reader_and_writer_denied_salary'] = True
        person_id = int(sql(src,'ops_owner',"SELECT id FROM employee WHERE employee_no='OPS-RESTORE'").stdout)
        insert = f"INSERT INTO contract(employee_id,contract_no,start_date) VALUES ({person_id},'OPS-SYNTHETIC-2','2027-01-01') RETURNING id;"
        failed = sql(dst, 'ops_reader', insert, check=False)
        require(failed.returncode and b'42501' in failed.stderr, '只读角色可录入')
        new_id = int(sql(dst, 'ops_writer', insert).stdout)
        first_id = int(sql(src, 'ops_owner',"SELECT id FROM contract WHERE contract_no='OPS-SYNTHETIC-1'").stdout)
        require(new_id > first_id and sql(dst,'ops_reader','SELECT count(*) FROM contract').stdout.strip()==b'2',
                '录入与编号续用有误')
        checks['reader_denied_write_and_writer_inserted_next_id'] = True
        require(snapshot(src,'ops_source_admin') == before, '操作副本时原合成库发生改变')
        checks['original_synthetic_source_unchanged'] = True
    except Exception as exc:
        failure = stage + ' / ' + (str(exc) if isinstance(exc,RuntimeError) else type(exc).__name__)
    finally:
        # 仅按本次随机唯一标签清理，包含中途退出的迁移辅助容器。
        owned = command(['docker','ps','-aq','--filter','label='+label]).stdout.decode().split()
        for cid in owned:
            command(['docker','rm','-fv',cid], check=False)
        if network_id:
            command(['docker','network','rm',network_id],check=False)
        checks['temporary_containers_removed'] = not command(
            ['docker','ps','-aq','--filter','label='+label]).stdout.strip()
        checks['temporary_network_removed'] = not command(
            ['docker','network','ls','-q','--filter','label='+label]).stdout.strip()
        evidence['finished_utc'] = datetime.now(timezone.utc).isoformat()
        evidence['status'] = 'PASS' if not failure and checks['temporary_containers_removed'] and checks['temporary_network_removed'] else 'NEEDS-FIX'
        if failure:
            evidence['failure'] = failure
        print(json.dumps(evidence, ensure_ascii=False, indent=2))
    return 0 if evidence['status'] == 'PASS' else 1


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('postgres','api','revision','migration-digest'):
        parser.add_argument('--'+key, required=True)
    sys.exit(run(parser.parse_args()))
