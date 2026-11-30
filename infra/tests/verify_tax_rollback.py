"""仅在服务器运行：在无端口临时库实测工资个税及公出出勤回退保护。"""
from pathlib import Path
import json
import platform
import subprocess
import time
from uuid import uuid4


def main():
    if platform.system() != 'Linux':
        raise SystemExit('请在服务器运行。')
    name = 'hrms-tax-rollback-' + uuid4().hex[:12]
    image = subprocess.check_output(['docker', 'inspect', 'hrms-postgres-1', '--format', '{{.Image}}'], text=True).strip()
    guard = (Path(__file__).parents[1] / 'scripts/check-payroll-tax-rollback.sql').read_text()
    def query(sql):
        return subprocess.run(['docker', 'exec', '-i', name, 'psql', '-X', '-v', 'ON_ERROR_STOP=1', '-U', 'test', '-d', 'test', '-Atq'], input=sql, text=True, capture_output=True)
    cases = [
        ('旧角色目录没有新显示设置', 'CREATE TABLE role(id int); INSERT INTO role VALUES(1);', True),
        ('新显示目录即使尚无角色也不退旧程序', 'CREATE TABLE role(id int,field_visibility json);', False),
        ('新角色默认隐藏不能退旧程序', "CREATE TABLE role(id int,field_visibility json); INSERT INTO role VALUES(1,'{}');", False),
        ('原角色部分显示也必须保留', "CREATE TABLE role(id int,field_visibility json); INSERT INTO role VALUES(1,'{\"employee:view_identity\":{\"personnel\":\"masked\"}}');", False),
        ('显示设置异常不能退旧程序绕过', "CREATE TABLE role(id int,field_visibility json); INSERT INTO role VALUES(1,'null');", False),
        ('核定新字段为空可兼容', 'CREATE TABLE attendance_lock_event(closing_basis json); INSERT INTO attendance_lock_event VALUES(NULL); CREATE TABLE daily_attendance(closing_result json,closing_basis json); INSERT INTO daily_attendance VALUES(NULL,NULL); CREATE TABLE payroll_detail(absence_payroll_basis json); INSERT INTO payroll_detail VALUES(NULL);', True),
        ('核定历史即使解锁也保留', "CREATE TABLE attendance_lock_event(closing_basis json,action text); INSERT INTO attendance_lock_event VALUES('{}','unlocked');", False),
        ('核定日报拒绝回退', "CREATE TABLE daily_attendance(closing_result json,closing_basis json); INSERT INTO daily_attendance VALUES('{}',NULL);", False),
        ('仅有核定日报依据也拒绝', "CREATE TABLE daily_attendance(closing_result json,closing_basis json); INSERT INTO daily_attendance VALUES(NULL,'{}');", False),
        ('核定旷工工资依据拒绝', "CREATE TABLE payroll_detail(absence_payroll_basis json); INSERT INTO payroll_detail VALUES('{}');", False),
        ('旧库无新增表', '', True),
        ('空规则和空资料', 'CREATE TABLE payroll_tax_policy(id int); CREATE TABLE payroll_tax_input(id int);', True),
        ('已保存规则', 'CREATE TABLE payroll_tax_policy(id int); INSERT INTO payroll_tax_policy VALUES(1);', False),
        ('已保存员工资料', 'CREATE TABLE payroll_tax_input(id int); INSERT INTO payroll_tax_input VALUES(1);', False),
        ('已有工资依据', "CREATE TABLE payroll_detail(tax_snapshot json); INSERT INTO payroll_detail VALUES('{}');", False),
        ('已有累计依据', "CREATE TABLE tax_ledger(tax_basis json); INSERT INTO tax_ledger VALUES('{}');", False),
        ('已有免税累计', 'CREATE TABLE tax_ledger(cumulative_tax_free numeric); INSERT INTO tax_ledger VALUES(100);', False),
        ('零元累计也是新记录', 'CREATE TABLE tax_ledger(cumulative_tax_free numeric); INSERT INTO tax_ledger VALUES(0);', False),
        ('旧记录新增字段为空', 'CREATE TABLE payroll_detail(tax_snapshot json); INSERT INTO payroll_detail VALUES(NULL); CREATE TABLE tax_ledger(tax_basis json,cumulative_tax_free numeric); INSERT INTO tax_ledger VALUES(NULL,NULL);', True),
        ('空公出出勤表', 'CREATE TABLE public_attendance_version(id int); CREATE TABLE public_attendance_event(id int);', True),
        ('公出出勤草稿也需保留', 'CREATE TABLE public_attendance_version(id int); INSERT INTO public_attendance_version VALUES(1);', False),
        ('公出出勤启停历史', 'CREATE TABLE public_attendance_event(id int); INSERT INTO public_attendance_event VALUES(1);', False),
        ('公出处理后的日报', "CREATE TABLE daily_attendance(public_result json,public_basis json); INSERT INTO daily_attendance VALUES('{}',NULL);", False),
        ('仅有公出依据也拒绝', "CREATE TABLE daily_attendance(public_result json,public_basis json); INSERT INTO daily_attendance VALUES(NULL,'{}');", False),
        ('公出处理后的月报', "CREATE TABLE attendance_month_summary(public_summary json); INSERT INTO attendance_month_summary VALUES('{}');", False),
        ('原日报月报新字段为空', 'CREATE TABLE daily_attendance(public_result json,public_basis json); INSERT INTO daily_attendance VALUES(NULL,NULL); CREATE TABLE attendance_month_summary(public_summary json); INSERT INTO attendance_month_summary VALUES(NULL);', True),
    ]
    checked = []
    try:
        subprocess.run(['docker', 'run', '-d', '--pull=never', '--name', name, '--network', 'none', '--cpus', '.5', '--memory', '512m', '--pids-limit', '128', '--tmpfs', '/var/lib/postgresql/data:rw,nosuid,size=128m', '-e', 'POSTGRES_USER=test', '-e', 'POSTGRES_DB=test', '-e', 'POSTGRES_HOST_AUTH_METHOD=trust', image], check=True, stdout=subprocess.DEVNULL)
        for _ in range(30):
            ready = subprocess.run(['docker', 'exec', name, 'psql', '-h', '127.0.0.1', '-U', 'test', '-d', 'test', '-Atqc', 'SELECT 1'], capture_output=True)
            if ready.returncode == 0:
                break
            time.sleep(1)
        else:
            raise RuntimeError('临时库未就绪')
        snapshot = "SELECT tablename||':'||md5(COALESCE((xpath('/table/row',query_to_xml(format('SELECT * FROM %I',tablename),true,false,'')))::text,'')) FROM pg_tables WHERE schemaname='public' ORDER BY tablename;"
        for label, setup, allowed in cases:
            assert query('DROP SCHEMA public CASCADE; CREATE SCHEMA public;' + setup).returncode == 0
            before = query(snapshot); assert before.returncode == 0
            result = query(guard)
            assert (result.returncode == 0) == allowed, label
            if not allowed:
                assert '自动回退已暂停' in result.stderr, label
            after = query(snapshot); assert after.returncode == 0 and before.stdout == after.stdout, label
            checked.append(label)
    finally:
        subprocess.run(['docker', 'rm', '-f', name], check=True, stdout=subprocess.DEVNULL)
    print(json.dumps(dict(status='PASS',cases=len(checked),checks=checked,source_business_untouched=True,temporary_resources_cleaned=True), ensure_ascii=False))


if __name__ == '__main__':
    main()
