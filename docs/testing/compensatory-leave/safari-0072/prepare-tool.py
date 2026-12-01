from pathlib import Path
import hashlib
import sys
original, destination = map(Path,sys.argv[1:])
assert hashlib.sha256(original.read_bytes()).hexdigest()=='25778ef41728d3165d39f3b26c2147daa3ac2cb2f5faa4c440e85122083abf9e'
s=original.read_text()
def replace(old,new):
    global s
    assert s.count(old)==1
    s=s.replace(old,new)
replace("CONTRACT_APPROVAL_REVISION =", """COMP_REVISION = '0072_comp_expiry_policy'
COMP_TABLES = {'salary_adjust_approval_effect','salary_contract_basis','insurance_monthly_change',
               'insurance_monthly_component','overtime_leave_credit'}
CONTRACT_APPROVAL_REVISION =""")
replace("in (TARGET_REVISION, DEPARTURE_REVISION),", "in (TARGET_REVISION, DEPARTURE_REVISION, CONTRACT_REVISION),")
replace("if prior['target_revision'] == DEPARTURE_REVISION:", "if prior['target_revision'] in (DEPARTURE_REVISION, CONTRACT_REVISION):")
replace("grandparent.get('target_revision') == TARGET_REVISION", "grandparent.get('target_revision') == (DEPARTURE_REVISION if prior['target_revision']==CONTRACT_REVISION else TARGET_REVISION)")
replace("self.target_revision = CONTRACT_REVISION if self.source_revision == DEPARTURE_REVISION else DEPARTURE_REVISION","self.target_revision = {CONTRACT_REVISION: COMP_REVISION, DEPARTURE_REVISION: CONTRACT_REVISION, TARGET_REVISION: DEPARTURE_REVISION}[self.source_revision]")
replace("        if projected and self.target_revision == DEPARTURE_REVISION:", """        if projected and self.target_revision == COMP_REVISION:
            fields = {'payroll_detail':['salary_rate_basis','insurance_basis'],
                      'leave_type':['balance_unit','balance_step','allow_overdraft','overdraft_limit',
                                    'comp_expiry_mode','comp_expiry_month','comp_expiry_anchor_year']}
            needle = '    rows=(await connection.execute'
            require(code.count(needle)==1,'只读核对助手不同')
            inserted = [
                '    new_fields='+repr(fields)+'.get(name, [])',
                '    if new_fields:',
                '     assert {col[0] for col in columns} >= set(new_fields)',
                '     columns = [col for col in columns if col[0] not in new_fields]',
                '     conditions = ["allow_overdraft IS DISTINCT FROM false" if c=="allow_overdraft" else "overdraft_limit IS DISTINCT FROM 0" if c=="overdraft_limit" else c+" IS NOT NULL" for c in new_fields]',
                '     assert await connection.scalar(text("SELECT count(*) FROM "+name+" WHERE "+" OR ".join(conditions))) == 0',
                '     rows=(await connection.execute(text("SELECT (to_jsonb(t)-CAST(:cols AS text[]))::text FROM "+name+" t"),{"cols":new_fields})).scalars().all()',
                '    else:',
                '     rows=(await connection.execute',
            ]
            code=code.replace(needle,chr(10).join(inserted))
        elif projected and self.target_revision == DEPARTURE_REVISION:""")
replace("        apps = application_files(api_manifest)", """        if self.target_revision == COMP_REVISION:
            require(api_manifest == web_manifest and api_manifest['revision']=='966d0ffe76b4a9548c983f9ab9603c5aaf5a792a',
                    '调休实操后台和网页必须采用已指定的同一版本')
            for item in ('upgrade', 'upgrade_manifest'):
                require(sha(protected(evidence[item]['path'])) == evidence[item]['sha256'], '升级证据改变')
            proof=json.loads(protected(evidence['upgrade']['path']).read_text())
            require(proof['status']=='PASS' and proof['source_revision']==CONTRACT_REVISION and
                    proof['target_revision']==COMP_REVISION and proof['independent_restore_on_source_revision_verified'] and
                    proof['source_rows_fields_and_running_containers_unchanged'] and proof['temporary_resources_cleaned'],
                    '当前版本未核对旧库升级和回退')
            certified=manifest(protected(evidence['upgrade_manifest']['path']))
            require(proof['source_manifest_sha256']==evidence['upgrade_manifest']['sha256'] and
                    {k:v for k,v in certified['files'].items() if k.startswith('apps/api/alembic/')} ==
                    {k:v for k,v in api_manifest['files'].items() if k.startswith('apps/api/alembic/')},'实际迁移与已验副本不同')
        apps = application_files(api_manifest)""")
at="        if self.target_revision == CONTRACT_REVISION:\n            self.upgrade_copy"
replace(at,"""        if self.target_revision == COMP_REVISION:
            self.upgrade_copy(COMP_REVISION, candidate_file)
            self.check_comp_copy(before)
            self.state['comp_copy_checked']=True
        elif self.target_revision == CONTRACT_REVISION:
            self.upgrade_copy""")
replace("    def check_previous_copy(self, before):", """    def check_comp_copy(self, before):
        after=self.snapshot(projected=True)
        require(set(after['tables'])==set(before['tables']) | COMP_TABLES, '调休升级后表不符')
        for name in COMP_TABLES:
            require(after['tables'].pop(name)['count']==0,'新记录表不为空')
        for part in ('constraints','indexes'):
            after[part]=[r for r in after[part] if r[0] not in COMP_TABLES]
        old=before['tables']['alembic_version']
        require(after['tables']['alembic_version']['columns']==old['columns'] and
                after['tables']['alembic_version']['count']==old['count']==1,'版本标记不符')
        after['tables']['alembic_version']=old
        self.equal(before,after)

    def check_previous_copy(self, before):""")
replace("        self.prepare_proxy_copies()\n        self.source_unchanged()", """        if self.target_revision == COMP_REVISION:
            require(self.state['script_sha256']==sha(__file__) and self.state.get('comp_copy_checked') is True,
                    '未完成这份调休副本核对')
            self.check_comp_copy(json.loads((self.output/'source-fingerprints.private.json').read_text()))
        self.prepare_proxy_copies()
        self.source_unchanged()""")
replace("            if self.target_revision == CONTRACT_REVISION:\n                homepage", "            if self.target_revision in (CONTRACT_REVISION, COMP_REVISION):\n                homepage")
replace("回退后的实操首页与保留的0063版本不同","回退后的实操首页与保留的原版本不同")
replace("'source_revision':self.source_revision,'contract_copy_and_new_tables_checked'","'source_revision':self.source_revision,'comp_copy_checked':self.state.get('comp_copy_checked'),'contract_copy_and_new_tables_checked'")
with destination.open('x') as f: f.write(s)
