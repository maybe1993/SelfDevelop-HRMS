"""通过合成用户的正常登录和申请接口，留一张供 Safari 核对的待办。"""
import json,sys,uuid,hashlib,struct,zlib
from pathlib import Path
import httpx
from contextlib import contextmanager

inputs=json.loads(sys.stdin.readline())
title='合成请假证明 · 待审批样例'
def check(r,code,stage):
    if r.status_code!=code:
        reason=r.json().get('error',{}).get('code') if r.headers.get('content-type','').startswith('application/json') and isinstance(r.json().get('error'),dict) else None
        raise RuntimeError(f'{stage} HTTP {r.status_code} {reason}')
    return r
@contextmanager
def login(which):
    c=httpx.Client(base_url='http://127.0.0.1:8000',timeout=15)
    resp=check(c.post('/api/v1/auth/login',json=inputs[which]),200,'登录')
    c.headers['X-CSRF-Token']=resp.json()['csrf_token']
    c.headers['Cookie']='; '.join(cookie.name+'='+cookie.value for cookie in c.cookies.jar)
    try:
        yield c
    finally:
        c.close()
def chunk(t,data):
    return struct.pack('>I',len(data))+t+data+struct.pack('>I',zlib.crc32(t+data))
png=(b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>2I5B',1,1,8,0,0,0,0))
     +chunk(b'IDAT',zlib.compress(b'\x00\x70'))+chunk(b'IEND',b''))
day=inputs['day']
with login('sample') as c:
    items=check(c.get('/api/v1/my/leave-types',params={'on_date':day}),200,'本人假别').json()['items']
    assert any(i['key']=='proof_safari_0073' and i['require_proof'] for i in items)
    existing=check(c.get('/api/v1/my/requests'),200,'本人申请清单').json()
    rows=existing if isinstance(existing,list) else existing['items']
    row=next((r for r in rows if r['title']==title),None)
    if row is None:
        first=check(c.post('/api/v1/leave-proofs', files={'file':('合成请假证明.png',png,'image/png')}),201,'上传合成证明').json()
        detail={'leave_type':'proof_safari_0073','start_date':day,'end_date':day,'start_time':'09:00',
                'end_time':'09:30','days':0.0625,'note':'仅用于独立站点核对证明','proof_id':first['id']}
        result=check(c.post('/api/v1/my/requests',json={'request_type':'leave','title':title,
            'detail':detail,'request_id':str(uuid.uuid5(uuid.NAMESPACE_DNS,'safari-proof-0073-sample'))}),201,'本人提交合成样例').json()
        iid=result['instance_id']
    else:
        iid=row.get('instance_id',row.get('id'))
    mine=check(c.get(f'/api/v1/my/requests/{iid}'),200,'本人资料').json()
    assert mine['status']=='pending' and mine['proof']
    proof=mine['proof']['id']
with login('reviewer') as c:
    pending=check(c.get('/api/v1/my/todo'),200,'审批人待办').json()
    todo=next(t for t in pending if t['instance_id']==iid)
    assert todo['proof']['id']==proof and todo['can_act']
    actual=check(c.get('/api/v1/leave-proofs/'+proof+'/download'),200,'审批人核对合成文件').content
    assert actual==png
print(json.dumps(dict(status='PASS',pending_sample_title=title,synthetic_png_verified=True,
                      reviewer_todo_can_act=True,employee_and_reviewer_file_ids_match=True),ensure_ascii=False))
