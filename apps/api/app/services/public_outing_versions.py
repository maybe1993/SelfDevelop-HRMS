"""公出参数核对存档；不选择计算版本，不调用任何考勤写入。"""
import json
from sqlalchemy import select
from app.models.attendance import OutingRule
from app.models.public_outing_version import PublicOutingRuleVersion
from app.models.system import Employee, Department, Position
from app.services.rule_versions import digest

FIELDS=('id','name','kind','scope_type','scope_values','status','min_minutes','step_minutes','max_minutes','punch_required','count_rest_days')
MESSAGE='仅供核对，可明确选一份外出草稿做只读覆盖预览，未用于实际考勤或工资；多份草稿不代表同时执行，不自动选版。'

def snapshot(source):
    return {k:getattr(source,k) for k in FIELDS}

def ids(value):
    if not isinstance(value,list) or not value or any(type(i) is not int or i<=0 for i in value) or len(set(value))!=len(value):
        raise ValueError('请明确选择不重复的有效员工，空名单不代表全公司')
    return sorted(value)

def scope(value):
    kind=value.get('scope_type');raw=value.get('scope_values')
    if isinstance(raw,str):
        try:raw=json.loads(raw)
        except ValueError:raise ValueError('原规则范围格式有误，请先核对') from None
    if kind=='all':
        if raw not in (None,[]):raise ValueError('全体范围含额外名单，请先核对')
        return kind,[]
    if kind not in ('employee','position','department'):raise ValueError('原规则范围类型无法核对')
    return kind,ids(raw)

def validate(value):
    if not isinstance(value,dict) or set(value)!=set(FIELDS):raise ValueError('规则快照字段不完整，请联系HR核对')
    if type(value['id']) is not int or value['id']<=0 or not isinstance(value['name'],str) or not value['name'].strip():raise ValueError('规则标识或名称无法核对')
    if value['kind'] not in ('trip','outing') or value['status']!='active':raise ValueError('请选择有效的出差或外出原规则')
    scope(value)
    for k,low,high in [('min_minutes',0,10080),('step_minutes',1,1440),('max_minutes',0,10080)]:
        v=value[k]
        if v is not None and (type(v) is not int or not low<=v<=high):raise ValueError('原规则分钟参数格式有误，请先核对')
    if any(type(value[k]) is not bool for k in ('punch_required','count_rest_days')):raise ValueError('原规则打卡或休息日标记无法核对')

async def references(db,value,employees):
    validate(value);chosen=ids(employees);kind,refs=scope(value)
    model={'employee':Employee,'position':Position,'department':Department}.get(kind)
    if model:
        statuses=['active','probation'] if kind=='employee' else ['active']
        actual=set((await db.scalars(select(model.id).where(model.id.in_(refs),model.status.in_(statuses)))).all())
        if actual!=set(refs):raise ValueError('原规则引用的人员、职位或直属部门已变化，请先核对')
    people=(await db.scalars(select(Employee).where(Employee.id.in_(chosen),Employee.status.in_(['active','probation'])))).all()
    if {e.id for e in people}!=set(chosen):raise ValueError('选定员工不存在或已停用，请重新选择')
    field={'employee':'id','position':'position_id','department':'department_id'}.get(kind)
    if field and any(getattr(e,field) not in refs for e in people):raise ValueError('有员工不在原规则范围内，请核对；部门只认直属部门')

def basis(row):
    return dict(source_id=row.source_id,version=row.version,snapshot=row.snapshot,employee_ids=row.employee_ids,
                effective_from=str(row.effective_from),effective_to=str(row.effective_to),created_by=row.created_by)

def verify(row):
    validate(row.snapshot)
    if row.snapshot['id']!=row.source_id or type(row.version) is not int or row.version<=0 or row.effective_to<row.effective_from or ids(row.employee_ids)!=row.employee_ids or digest(basis(row))!=row.digest:
        raise ValueError('核对版本的范围、日期或摘要不一致，请联系HR核对，旧资料未改写')

async def state(db,row):
    try:
        verify(row)
        live=await db.get(OutingRule,row.source_id,populate_existing=True)
        if live is None or digest(snapshot(live))!=digest(row.snapshot):raise ValueError('原规则已变化，旧快照保留；请重新核对并另存版本')
        await references(db,row.snapshot,row.employee_ids)
        return 'review_only','已核对保存时的参数；仅供核对，不代表已启用或计时'
    except (ValueError,TypeError,KeyError,AttributeError) as exc:return 'needs_review',str(exc)

async def save(db,source_id,expected_digest,employees,start,end,actor):
    if end<start:raise ValueError('结束日期不能早于开始日期')
    chosen=ids(employees)
    source=await db.scalar(select(OutingRule).where(OutingRule.id==source_id).with_for_update().execution_options(populate_existing=True))
    if source is None:raise ValueError('原规则不存在，请重新选择')
    value=snapshot(source)
    if digest(value)!=expected_digest:raise ValueError('原规则已变化，请重新读取参数后再保存')
    await references(db,value,chosen)
    rows=(await db.scalars(select(PublicOutingRuleVersion).where(PublicOutingRuleVersion.source_id==source_id).order_by(PublicOutingRuleVersion.version))).all()
    for old in rows:
        verify(old)
        if old.snapshot==value and old.employee_ids==chosen and old.effective_from==start and old.effective_to==end:return old,True
    row=PublicOutingRuleVersion(source_id=source_id,version=max((r.version for r in rows),default=0)+1,snapshot=value,employee_ids=chosen,effective_from=start,effective_to=end,created_by=actor)
    row.digest=digest(basis(row));db.add(row);await db.flush();return row,False
