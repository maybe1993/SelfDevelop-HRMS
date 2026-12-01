from pathlib import Path
import hashlib
import sys
original,destination=map(Path,sys.argv[1:])
assert hashlib.sha256(original.read_bytes()).hexdigest()=='7d69bbb2c98d5e70723ebce79d20a4e0e88ad17dcd20e05f04b90cb6689b9eb9'
s=original.read_text()
def rep(a,b):
    global s
    assert s.count(a)==1
    s=s.replace(a,b)
rep("COMP_REVISION =", "PROOF_REVISION='0073_leave_proof_original'\nCOMP_REVISION =")
rep("in (TARGET_REVISION, DEPARTURE_REVISION, CONTRACT_REVISION),", "in (TARGET_REVISION, DEPARTURE_REVISION, CONTRACT_REVISION, COMP_REVISION),")
rep("if prior['target_revision'] in (DEPARTURE_REVISION, CONTRACT_REVISION):", "if prior['target_revision'] in (DEPARTURE_REVISION, CONTRACT_REVISION, COMP_REVISION):")
rep("(DEPARTURE_REVISION if prior['target_revision']==CONTRACT_REVISION else TARGET_REVISION)", "{DEPARTURE_REVISION:TARGET_REVISION,CONTRACT_REVISION:DEPARTURE_REVISION,COMP_REVISION:CONTRACT_REVISION}[prior['target_revision']]")
rep("self.target_revision = {CONTRACT_REVISION:", "self.target_revision = {COMP_REVISION:PROOF_REVISION,CONTRACT_REVISION:")
rep("        apps = application_files(api_manifest)", """        if self.target_revision==PROOF_REVISION:
            require(api_manifest == web_manifest and api_manifest['revision']=='27f5b15991cec8034336ce30d234f7bd038c7d24',
                    '请假证明的两个镜像必须采用同一份来源')
            prior=protected(evidence['old_proof_restore']['path'])
            require(sha(prior)==evidence['old_proof_restore']['sha256'], '原件还原记录已变化')
            proof=json.loads(prior.read_text())
            require(proof['status']=='PASS' and proof['preserved_attachments_and_audit'] and
                    proof['preserved_originals']==proof['preserved_prior_downloads']==3 and
                    proof['superseded_file_denied_after_restore'] and proof['unrelated_employee_denied_after_restore'],
                    '三份原件及其查看范围未核对')
        apps = application_files(api_manifest)""")
a="        if self.target_revision == COMP_REVISION:\n            self.upgrade_copy"
rep(a,"""        if self.target_revision == PROOF_REVISION:
            self.upgrade_copy(PROOF_REVISION,candidate_file)
            self.check_proof_copy(before)
            self.state['proof_copy_checked']=True
        elif self.target_revision == COMP_REVISION:
            self.upgrade_copy""")
rep("    def check_comp_copy(self, before):","""    def check_proof_copy(self,before):
        added={'leave_proof','leave_proof_download'}
        after=self.snapshot()
        require(set(after['tables'])==set(before['tables'])|added, '版本增加的业务表不符')
        proof_columns={r[0] for r in after['tables']['leave_proof']['columns']}
        require({'filename','content','size_bytes','sha256','instance_id','leave_record_id','employee_id','uploaded_by','active'}<=proof_columns,
                '证明原件信息不齐')
        require({'proof_id','user_id','access_as','created_at'}<={r[0] for r in after['tables']['leave_proof_download']['columns']},
                '查看记录信息不齐')
        for table in added:
            require(after['tables'].pop(table)['count']==0,'旧资料出现未经办理的原件或下载')
        idx={r[1]:r[2] for r in after['indexes'] if r[0]=='leave_proof'}
        for typ,col in (('instance','instance_id'),('record','leave_record_id')):
            text=idx['uq_leave_proof_current_'+typ]
            require('CREATE UNIQUE INDEX' in text and col in text and 'active' in text,'同单当前原件的限制不符')
        for part in ('constraints','indexes'):
            after[part]=[row for row in after[part] if row[0] not in added]
        old=before['tables']['alembic_version']
        require(after['tables']['alembic_version']['count']==old['count']==1 and
                after['tables']['alembic_version']['columns']==old['columns'],'版本标记不符')
        after['tables']['alembic_version']=old
        self.equal(before,after)

    def check_comp_copy(self, before):""")
a="        self.prepare_proxy_copies()\n        self.source_unchanged()"
rep(a,"""        if self.target_revision==PROOF_REVISION:
            require(self.state['script_sha256']==sha(__file__) and self.state.get('proof_copy_checked'), '请假证明副本未核对')
            self.check_proof_copy(json.loads((self.output/'source-fingerprints.private.json').read_text()))
        self.prepare_proxy_copies()
        self.source_unchanged()""")
rep("if self.target_revision in (CONTRACT_REVISION, COMP_REVISION):", "if self.target_revision in (CONTRACT_REVISION, COMP_REVISION, PROOF_REVISION):")
rep("'comp_copy_checked':self.state.get('comp_copy_checked')", "'proof_copy_checked':self.state.get('proof_copy_checked'),'comp_copy_checked':self.state.get('comp_copy_checked')")
with destination.open('x') as f:f.write(s)
