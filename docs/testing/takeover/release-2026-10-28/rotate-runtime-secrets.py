"""一次性服务器运维脚本。密钥仅留在服务器受保护配置内，输出只含结果。"""
import datetime
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import time
from urllib.parse import urlsplit, urlunsplit, unquote, quote

ROOT = Path('/opt/hrms')
STATE = Path('/opt/hrms-release-backups/fdb6039-20261028-r1')
TAG = 'fdb6039-20261028-r1'
os.chdir(ROOT)
os.umask(0o077)
lock = (STATE / 'rotation.lock').open('w')
fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
status = {'status': 'IN_PROGRESS', 'phase': 'preflight', 'changed_names': ['POSTGRES_PASSWORD', 'DATABASE_URL', 'REDIS_PASSWORD', 'REDIS_URL', 'SECRET_KEY', 'CSRF_SECRET']}

def record(phase):
    status['phase'] = phase
    status['updated_at_utc'] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    (STATE / 'rotation-status.json').write_text(json.dumps(status, indent=2) + '\n')
    print('密钥轮换步骤：' + phase, flush=True)


def run(args, data=None):
    result = subprocess.run(args, input=data, capture_output=True, text=True,
                            env={**os.environ, 'HRMS_ROOT': str(ROOT), 'IMAGE_TAG': TAG})
    if result.returncode:
        raise RuntimeError('命令未通过，当前步骤：' + status['phase'])
    return result.stdout


api_image = json.loads((STATE / 'api-audit.json').read_text())['image']
assert json.loads(run(['docker', 'inspect', 'hrms-api-1']))[0]['Image'] == api_image
read_env = "from dotenv import dotenv_values; import json; print(json.dumps(dotenv_values('/run/hrms.env')))"
old = json.loads(run(['docker', 'run', '--rm', '--pull=never', '--network', 'none', '--read-only', '--user', '0',
                     '-v', str(ROOT / '.env') + ':/run/hrms.env:ro', '--entrypoint', 'python', api_image, '-c', read_env]))
assert old.get('IMAGE_TAG') == TAG
before = STATE / 'env.before-rotation'
assert not before.exists(), '本次密钥轮换已经开始过，需先回读状态，不能盲目重跑'
shutil.copy2(ROOT / '.env', before)
before.chmod(0o600)
new = dict(old)
new.update(POSTGRES_PASSWORD=secrets.token_hex(32), REDIS_PASSWORD=secrets.token_hex(32),
           SECRET_KEY=secrets.token_hex(32), CSRF_SECRET=secrets.token_hex(32))


def with_password(url, password):
    parts = urlsplit(url)
    host = parts.hostname
    assert host
    if ':' in host:
        host = '[' + host + ']'
    if parts.port:
        host += ':' + str(parts.port)
    user = quote(unquote(parts.username or ''), safe='')
    return urlunsplit(parts._replace(netloc=user + ':' + password + '@' + host))


assert unquote(urlsplit(old['DATABASE_URL']).username) == old['POSTGRES_USER']
new['DATABASE_URL'] = with_password(old['DATABASE_URL'], new['POSTGRES_PASSWORD'])
new['REDIS_URL'] = with_password(old['REDIS_URL'], new['REDIS_PASSWORD'])
content = (ROOT / '.env').read_text()
for name in status['changed_names']:
    line = name + '=' + json.dumps(new[name]) + '\n'
    pattern = r'(?m)^(?:export\s+)?' + re.escape(name) + r'\s*=.*\n?'
    content = re.sub(pattern, lambda m: line, content) if re.search(pattern, content) else content.rstrip() + '\n' + line
next_env = STATE / 'env.after-rotation'
next_env.write_text(content)
next_env.chmod(0o600)
compose = ['docker', 'compose', '-f', 'infra/docker-compose.yml', '--env-file', '.env']


def set_database_password(value):
    role = '"' + old['POSTGRES_USER'].replace('"', '""') + '"'
    literal = "'" + value.replace("'", "''") + "'"
    sql = 'ALTER ROLE ' + role + ' PASSWORD ' + literal + ';\n'
    run(['docker', 'exec', '-i', 'hrms-postgres-1', 'sh', '-c',
         'exec psql -X -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'], sql)


def wait(names):
    for _ in range(60):
        if all(json.loads(run(['docker', 'inspect', name]))[0]['State'].get('Health', {}).get('Status') == 'healthy' for name in names):
            return
        time.sleep(2)
    raise RuntimeError('服务在轮换后未能就绪')


def restart():
    run(compose + ['up', '-d', '--no-deps', 'postgres', 'redis'])
    wait(['hrms-postgres-1', 'hrms-redis-1'])
    run(compose + ['up', '-d', '--no-deps', 'api'])
    wait(['hrms-api-1'])
    run(compose + ['exec', '-T', 'nginx', 'nginx', '-t'], '')
    run(compose + ['exec', '-T', 'nginx', 'nginx', '-s', 'reload'], '')
    run(['curl', '--fail', '--silent', '--show-error', 'http://127.0.0.1:8080/readyz'])


changed_database = False
try:
    record('protected_configuration_prepared')
    set_database_password(new['POSTGRES_PASSWORD'])
    changed_database = True
    record('database_role_updated')
    temporary = ROOT / '.env.rotation-tmp'
    shutil.copy2(next_env, temporary)
    os.replace(temporary, ROOT / '.env')
    restart()
    record('services_restarted')
    check_code = '''import json, psycopg2, redis
from app.core.config import get_settings
s=get_settings()
old=OLD_VALUES
new_db=psycopg2.connect(s.DATABASE_URL.replace('+asyncpg',''),connect_timeout=5)
with new_db.cursor() as c: c.execute('SELECT 1'); assert c.fetchone()==(1,)
new_db.close()
old_db_rejected=False
try:
    connection=psycopg2.connect(old['DATABASE_URL'].replace('+asyncpg',''),connect_timeout=5)
    connection.close()
except psycopg2.OperationalError as exc:
    old_db_rejected='password authentication failed' in str(exc)
client=redis.Redis.from_url(s.REDIS_URL,socket_connect_timeout=5)
assert client.ping()
old_redis_rejected=False
try: redis.Redis.from_url(old['REDIS_URL'],socket_connect_timeout=5).ping()
except redis.AuthenticationError: old_redis_rejected=True
assert old_db_rejected and old_redis_rejected
assert s.SECRET_KEY!=old['SECRET_KEY'] and s.CSRF_SECRET!=old['CSRF_SECRET']
print(json.dumps(dict(new_database_auth=True,new_redis_auth=True,old_database_password_rejected=old_db_rejected,old_redis_password_rejected=old_redis_rejected,application_keys_changed=True)))
'''.replace('OLD_VALUES', repr({k: old[k] for k in ['DATABASE_URL', 'REDIS_URL', 'SECRET_KEY', 'CSRF_SECRET']}))
    checks = json.loads(run(['docker', 'exec', '-i', 'hrms-api-1', 'python', '-'], check_code))
    status.update(status='PASS', checks=checks, sessions_require_login=True)
    record('verified')
    print('运行密钥已轮换，新连接有效，旧数据库及 Redis 口令已确认拒绝。', flush=True)
except Exception:
    record('restoring_previous_configuration')
    try:
        if changed_database:
            set_database_password(old['POSTGRES_PASSWORD'])
        shutil.copy2(before, ROOT / '.env')
        restart()
        status.update(status='FAILED_RESTORED')
        record('previous_configuration_restored')
    except Exception:
        status.update(status='FAILED_NEEDS_ATTENTION')
        record('manual_recovery_required')
    print('密钥轮换未通过，请按受保护目录中的状态和配置检查；未输出口令。', file=sys.stderr)
    sys.exit(1)
