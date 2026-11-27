"""考勤豁免核对存档：只保存当时的范围，不调用考勤或工资写入。"""
from datetime import date
from sqlalchemy import select,text
from app.models.attendance import AttendanceExempt,LeaveType
from app.models.exempt_version import AttendanceExemptVersion
from app.models.system import Employee,Department
from app.services.rule_versions import digest
from app.services.public_outing_versions import ids
from app.services.attendance_freshness import lock_sources

FIELDS=('id','target_type','target_id','reason','no_punch_display')
MESSAGE='仅供核对，尚未免除考勤异常或改变工时、工资；多份草稿只供对比，不自动选用或启用。'

def snapshot(source):
    return {k:getattr(source,k) for k in FIELDS}

def validate(value):
    if not isinstance(value,dict) or set(value)!=set(FIELDS):raise ValueError('原设置记录不完整，请重新读取')
    if type(value['id']) is not int or value['id']<=0 or type(value['target_id']) is not int or value['target_id']<=0 or value['target_type'] not in ('employee','department'):
        raise ValueError('原设置的人员或部门无法核对')
    if value['reason'] is not None and (not isinstance(value['reason'],str) or len(value['reason'])>255):raise ValueError('原设置原因无法核对')
    if type(value['no_punch_display']) is not bool:raise ValueError('原隐藏标记无法核对，不能推断豁免含义')

async def references(db,value,employees,*,lock=False):
    validate(value);chosen=ids(employees);department=None
    if value['target_type']=='department':
        q=select(Department).where(Department.id==value['target_id']).execution_options(populate_existing=True)
        if lock:q=q.with_for_update()
        department=await db.scalar(q)
        if department is None or department.status!='active':raise ValueError('原直属部门不存在或已停用，请重新核对')
    q=select(Employee).where(Employee.id.in_(chosen)).order_by(Employee.id).execution_options(populate_existing=True)
    if lock:q=q.with_for_update()
    people=(await db.scalars(q)).all()
    if len(people)!=len(chosen) or any(e.status not in ('active','probation') for e in people):raise ValueError('选定员工不存在或已停用，请重新选择')
    if any((e.id if value['target_type']=='employee' else e.department_id)!=value['target_id'] for e in people):raise ValueError('有员工不在原设置范围内；部门只认当前直属员工，不包含下级部门')
    return dict(employees=[dict(id=e.id,department_id=e.department_id,status=e.status) for e in people],department=dict(id=department.id,status=department.status) if department else None)

async def catalog(db,*,lock=False):
    if lock:await db.execute(text('LOCK TABLE leave_type IN SHARE MODE'))
    rows=(await db.scalars(select(LeaveType).where(LeaveType.status=='active').order_by(LeaveType.id).execution_options(populate_existing=True))).all()
    return [dict(id=r.id,key=r.key,name=r.name) for r in rows]

def policy_validate(value):
    if not isinstance(value,dict) or set(value)!={'punch_exempt','leave_type_keys','catalog'} or type(value['punch_exempt']) is not bool or not isinstance(value['catalog'],list):raise ValueError('全勤核对参数不完整，请重新读取后保存')
    keys=value['leave_type_keys'];cat=value['catalog']
    if any(not isinstance(x,dict) or set(x)!={'id','key','name'} or type(x['id']) is not int or x['id']<=0 or not isinstance(x['key'],str) or not x['key'] or not isinstance(x['name'],str) for x in cat):raise ValueError('保存时的假别目录无法核对')
    known=[x['key'] for x in cat]
    if len({x['id'] for x in cat})!=len(cat) or len(set(known))!=len(known) or not isinstance(keys,list) or any(not isinstance(k,str) for k in keys) or keys!=sorted(set(keys)) or not set(keys)<=set(known):raise ValueError('豁免假别名单无法核对')

def basis(row):
    value=dict(source_id=row.source_id,version=row.version,snapshot=row.snapshot,references=row.references,employee_ids=row.employee_ids,effective_from=str(row.effective_from),effective_to=str(row.effective_to),created_by=row.created_by)
    if row.attendance_policy is not None:value['attendance_policy']=row.attendance_policy
    return value

def verify(row):
    validate(row.snapshot)
    if row.attendance_policy is not None:policy_validate(row.attendance_policy)
    if row.snapshot['id']!=row.source_id or type(row.version) is not int or row.version<=0 or not isinstance(row.effective_from,date) or not isinstance(row.effective_to,date) or row.effective_to<row.effective_from or ids(row.employee_ids)!=row.employee_ids or not isinstance(row.references,dict) or digest(basis(row))!=row.digest:
        raise ValueError('核对记录的名单、日期或核对信息异常，请联系HR核对，原资料未改写')

async def state(db,row):
    try:
        verify(row)
        live=await db.get(AttendanceExempt,row.source_id,populate_existing=True)
        if live is None or snapshot(live)!=row.snapshot:raise ValueError('原设置已变化或移除，旧记录保留；请重新核对并另存版本')
        current=await references(db,row.snapshot,row.employee_ids)
        if current!=row.references:raise ValueError('员工或直属部门资料已变化，旧记录保留；请重新核对并另存版本')
        if row.attendance_policy is not None and row.attendance_policy['catalog']!=await catalog(db):raise ValueError('假别目录已变化，请重新核对')
        return 'review_only',MESSAGE
    except (ValueError,TypeError,KeyError,AttributeError):return 'needs_review','原设置、人员或核对记录已变化，请重新核对；旧记录保留，尚未启用豁免。'

async def save(db,source_id,expected_digest,employees,start,end,actor,policy=None):
    if end<start:raise ValueError('结束日期不能早于开始日期')
    chosen=ids(employees)
    await lock_sources(db)
    source=await db.scalar(select(AttendanceExempt).where(AttendanceExempt.id==source_id).with_for_update().execution_options(populate_existing=True))
    if source is None:raise ValueError('原设置不存在，请重新选择')
    value=snapshot(source)
    if digest(value)!=expected_digest:raise ValueError('原设置已变化，请重新读取后再保存')
    attendance_policy=None
    if policy is not None:
        cat=await catalog(db,lock=True)
        if policy['expected_catalog_digest']!=digest(cat):raise ValueError('假别目录已变化，请重新读取后再保存')
        attendance_policy=dict(punch_exempt=policy['punch_exempt'],leave_type_keys=sorted(policy['leave_type_keys']),catalog=cat)
        if len(set(policy['leave_type_keys']))!=len(policy['leave_type_keys']):raise ValueError('豁免假别不能重复选择')
        policy_validate(attendance_policy)
    refs=await references(db,value,chosen,lock=True)
    rows=(await db.scalars(select(AttendanceExemptVersion).where(AttendanceExemptVersion.source_id==source_id).order_by(AttendanceExemptVersion.version))).all()
    for old in rows:
        verify(old)
        if old.attendance_policy==attendance_policy and old.snapshot==value and old.references==refs and old.employee_ids==chosen and old.effective_from==start and old.effective_to==end:return old,True
    row=AttendanceExemptVersion(source_id=source_id,version=max((r.version for r in rows),default=0)+1,snapshot=value,references=refs,attendance_policy=attendance_policy,employee_ids=chosen,effective_from=start,effective_to=end,created_by=actor)
    row.digest=digest(basis(row));db.add(row);await db.flush();return row,False
