"""员工申请的输入契约、可信字段与重试标识；不执行审批后业务回写。"""
from datetime import date,time
from decimal import Decimal,ROUND_HALF_UP
import hashlib,json
from typing import Literal
from uuid import UUID
from pydantic import BaseModel,ConfigDict,Field,StrictInt,ValidationError,field_validator,model_validator

RESERVED=frozenset({'employee_id','employee_no','user_id','applicant_id','applicant_employee_id','applicant_name','request_type','business_type','business_id','status','idempotency_key','source_request_id','title','action_count','template_version_id','target_department_name','target_position_name'})
class Detail(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)
    note: str|None=Field(default=None,max_length=2000)
    @field_validator('note',mode='before')
    @classmethod
    def note_type(cls,v):
        if v is not None and not isinstance(v,str):raise ValueError('说明请填写文字')
        return v

class DateRange(Detail):
    start_date: date
    end_date: date
    @field_validator('start_date','end_date',mode='before')
    @classmethod
    def exact_date(cls,v):
        if not isinstance(v,str) or len(v)!=10:raise ValueError('日期请使用年-月-日格式')
        try:return date.fromisoformat(v)
        except ValueError:raise ValueError('日期无效，请核对年月日')
    @model_validator(mode='after')
    def chronological(self):
        if self.end_date<self.start_date:raise ValueError('结束日期不能早于开始日期')
        return self

def minute(value,end=False):
    if value=='24:00' and end:return 1440
    if not isinstance(value,str) or len(value)!=5 or value[2]!=':':raise ValueError('时间请使用小时:分钟格式')
    try:t=time.fromisoformat(value)
    except ValueError:raise ValueError('时间无效，请核对小时和分钟')
    return t.hour*60+t.minute

class LeaveDetail(DateRange):
    proof_id: UUID | None = None
    leave_type: str = Field(min_length=1, max_length=24, pattern=r'^[a-z][a-z0-9_]*$')
    days: Decimal=Field(default=Decimal('1'),gt=0,le=366)
    start_time: str='00:00'
    end_time: str='24:00'
    @model_validator(mode='after')
    def valid_interval(self):
        a=minute(self.start_time);b=minute(self.end_time,True)
        if (self.end_date-self.start_date).days*1440+b<=a:raise ValueError('请假结束时间必须晚于开始时间')
        return self
class OvertimeDetail(Detail):
    ot_date: date
    start_time: str
    end_time: str
    hours: Decimal=Field(gt=0,le=24)
    ot_kind: Literal['workday','restday','holiday']
    @field_validator('ot_date',mode='before')
    @classmethod
    def exact_date(cls,v):return DateRange.exact_date(v)
    @model_validator(mode='after')
    def valid_times(self):
        a,b=minute(self.start_time),minute(self.end_time,True)
        if a==b:raise ValueError('加班开始与结束时间不能相同')
        span=b-a if b>a else b+1440-a
        if self.hours!=(Decimal(span)/60).quantize(Decimal('.01'),rounding=ROUND_HALF_UP):raise ValueError('小时数需与起止时间一致，按两位小数填写；跨午夜按连续时段计算')
        return self
class TripDetail(DateRange):
    destination: str=Field(min_length=1,max_length=128)
class TimedTripDetail(TripDetail):
    time_mode: Literal['specified']
    start_time: str
    end_time: str
    @model_validator(mode='after')
    def valid_times(self):
        a,b=minute(self.start_time),minute(self.end_time)
        if (self.end_date-self.start_date).days*1440+b<=a:
            raise ValueError('出差结束时间必须晚于开始时间；跨午夜请填写次日日期')
        return self

class DatedDetail(Detail):
    date: date
    @field_validator('date',mode='before')
    @classmethod
    def exact_date(cls,v):return DateRange.exact_date(v)
class OutingDetail(DatedDetail):
    destination: str=Field(min_length=1,max_length=128)
    start_time: str
    end_time: str
    @model_validator(mode='after')
    def valid_times(self):
        if minute(self.end_time,True)<=minute(self.start_time):raise ValueError('外出结束时间必须晚于开始时间；跨天请使用出差申请')
        return self
class CompensatoryDetail(DatedDetail):
    hours: Decimal=Field(gt=0,le=24)
class MakeupDetail(DatedDetail):
    punch_type: Literal['punch_in','punch_out']
    time: str
    work_date: date | None = None
    correct_existing: bool = False
    out_date: date | None = None
    out_time: str | None = None
    time_occurrence: Literal['first', 'second'] | None = None
    out_time_occurrence: Literal['first', 'second'] | None = None
    @field_validator('work_date', 'out_date', mode='before')
    @classmethod
    def exact_work_date(cls,v):return None if v is None else DateRange.exact_date(v)
    @field_validator('time')
    @classmethod
    def valid_time(cls,v):minute(v);return v
    @model_validator(mode='after')
    def valid_target(self):
        if self.time_occurrence and not self.work_date:
            raise ValueError('选择重复时刻时须填写排班日期')
        if self.out_time_occurrence and (not self.out_date or not self.out_time or not self.work_date):
            raise ValueError('选择重复下班时刻时须填写排班日期及下班日期、时间')
        if self.correct_existing and (not self.work_date or self.out_date or self.out_time or not (self.note or '').strip()):
            raise ValueError('更正已有打卡时，请填写排班日期、正确时刻和更正原因，每次只更正一张')
        if self.out_date is not None or self.out_time is not None:
            if not self.out_date or not self.out_time or not self.work_date or self.punch_type != 'punch_in':
                raise ValueError('同时补两张卡时，请填写排班日期和实际上下班日期、时间')
            offset = (self.out_date - self.work_date).days
            end = offset * 1440 + minute(self.out_time)
            ambiguous_order = self.time_occurrence is not None or self.out_time_occurrence is not None
            if offset not in (0, 1) or (end <= minute(self.time) and not ambiguous_order):
                raise ValueError('下班时间须晚于上班时间，实际下班日期可选排班当天或次日')
        if self.work_date is not None:
            offset=(self.date-self.work_date).days
            if offset not in (0,1) or (offset and self.punch_type!='punch_out'):
                raise ValueError('实际日期须为排班当天，跨夜下班卡可选次日')
        return self

class ContractDetail(Detail):
    contract_action: Literal['sign', 'renew', 'amend', 'terminate']
    contract_id: StrictInt | None = Field(default=None, gt=0, le=2147483647)
    expected_contract_version: str | None = Field(default=None, pattern=r'^[0-9a-f]{64}$')
    contract_no: str | None = Field(default=None, min_length=1, max_length=64)
    contract_type: Literal['fixed_term', 'open_ended'] | None = None
    contract_category: Literal['labor', 'labor_renewal', 'intern', 'part_time', 'labor_service',
                               'confidentiality', 'non_compete', 'other'] | None = None
    start_date: date | None = None
    end_date: date | None = None
    signed_date: date | None = None
    probation_months: StrictInt | None = Field(default=None, ge=0, le=72)
    remark: str | None = Field(default=None, max_length=500)

    @field_validator('start_date', 'end_date', 'signed_date', mode='before')
    @classmethod
    def exact_date(cls, value):
        return None if value is None else DateRange.exact_date(value)

    @model_validator(mode='after')
    def action_fields(self):
        terms = {'start_date', 'end_date', 'signed_date', 'probation_months'}
        amend = terms | {'contract_type', 'contract_category', 'remark'}
        allowed = {'sign': terms | {'contract_type', 'contract_category', 'contract_no'},
                   'renew': terms | {'remark'}, 'amend': amend, 'terminate': {'remark'}}
        selected = self.model_fields_set - {'contract_action', 'note'}
        if self.contract_action != 'sign':
            if self.contract_id is None or not self.expected_contract_version:
                raise ValueError('请从本人的合同中选择要办理的原合同')
            selected = selected - {'contract_id', 'expected_contract_version'}
        if selected - allowed[self.contract_action]:
            raise ValueError('这项合同办理方式包含不适用的项目，请核对后提交')
        if self.contract_action == 'sign' and not self.contract_no:
            raise ValueError('新签合同请填写合同编号')
        if self.contract_action in ('sign', 'renew') and self.start_date is None:
            raise ValueError('请填写合同起始日期')
        if self.contract_action == 'amend' and not any(getattr(self, k) is not None for k in selected):
            raise ValueError('请至少填写一项需要变更的合同条款')
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError('合同到期日不能早于起始日')
        return self


class SalaryAdjustDetail(Detail):
    effective_date: date
    salary_kind: Literal['monthly', 'annual']
    new_amount: Decimal = Field(ge=0, max_digits=14, decimal_places=2)
    expected_salary_version: str = Field(pattern=r'^[0-9a-f]{64}$')

    @field_validator('effective_date', mode='before')
    @classmethod
    def exact_date(cls, value):
        day = DateRange.exact_date(value)
        if not 1900 <= day.year <= 9998:
            raise ValueError('请选择有效的调薪年份')
        return day


class TrainingDetail(Detail):
    training_plan_id: StrictInt = Field(gt=0, le=2147483647)


class RegularDetail(Detail):
    effective_date: date
    @field_validator('effective_date', mode='before')
    @classmethod
    def exact_date(cls, value):
        return DateRange.exact_date(value)


class TransferDetail(RegularDetail):
    department_id: StrictInt = Field(gt=0, le=2147483647)
    position_id: StrictInt | None = Field(default=None, gt=0, le=2147483647)


class ResignDetail(Detail):
    last_work_date: date
    last_pay_date: date

    @field_validator('last_work_date', 'last_pay_date', mode='before')
    @classmethod
    def exact_date(cls, value):
        return DateRange.exact_date(value)


SCHEMAS={'salary_adjust':SalaryAdjustDetail,'contract':ContractDetail,'leave':LeaveDetail,'overtime':OvertimeDetail,'business_trip':TripDetail,'outing':OutingDetail,'compensatory':CompensatoryDetail,'makeup':MakeupDetail,'training':TrainingDetail,'resign':ResignDetail,'regular':RegularDetail,'transfer':TransferDetail}
LABELS={'proof_id':'请假证明','salary_kind':'调薪方式','new_amount':'调整后金额','expected_salary_version':'原薪资依据','contract_action':'合同办理方式','contract_id':'原合同','expected_contract_version':'原合同','contract_no':'合同编号','contract_category':'合同性质','contract_type':'合同期限类型','probation_months':'试用月数','signed_date':'签订日期','remark':'合同备注','last_work_date':'最后工作日期','last_pay_date':'最后计薪日期','start_date':'开始日期','end_date':'结束日期','date':'日期','ot_date':'加班日期','days':'请假天数','hours':'小时数','start_time':'开始时间','end_time':'结束时间','time':'补卡时间','punch_type':'补卡类型','leave_type':'假别','ot_kind':'加班类型','time_mode':'申报时刻模式','destination':'目的地','note':'说明','training_plan_id':'培训计划','effective_date':'生效日期','department_id':'目标部门','position_id':'目标岗位'}

# 这些数值确实写入申请记录，且审批条件可以按数字比较。
def condition_fields(business_type):
    schema = SCHEMAS.get(business_type)
    if not schema:
        return []
    return [{"value": key, "label": LABELS[key]} for key in ("days", "hours", "new_amount")
            if key in schema.model_fields]


def reject_reserved(detail):
    def walk(value):
        if isinstance(value,dict):
            for key,v in value.items():
                if key in RESERVED or key.startswith('_'):raise ValueError('申请人、申请类型和系统处理信息不能由表单修改')
                walk(v)
        elif isinstance(value,list):
            for v in value:walk(v)
    walk(detail)

def normalize_detail(kind,detail):
    reject_reserved(detail)
    try:
        raw=json.dumps(detail,ensure_ascii=False,allow_nan=False)
    except (TypeError,ValueError,OverflowError,RecursionError):raise ValueError('申请内容格式有误，数值必须是有效数字')
    if len(raw.encode())>65536:raise ValueError('申请内容过长，请精简后再提交')
    if kind not in SCHEMAS:return detail.copy()
    try:
        schema=TimedTripDetail if kind=='business_trip' and any(k in detail for k in ('time_mode','start_time','end_time')) else SCHEMAS[kind]
        obj=schema.model_validate(detail)
    except ValidationError as exc:
        error=exc.errors()[0];field=str(error['loc'][0]) if error['loc'] else ''
        if error['type']=='value_error':raise ValueError(str(error['ctx']['error']))
        if error['type']=='extra_forbidden':raise ValueError('申请包含不支持的字段，请核对表单')
        raise ValueError('请核对'+LABELS.get(field,'申请内容')+'，必填内容不能留空，日期、时间和数值需有效')
    out=obj.model_dump(mode='json', exclude_none=kind == 'contract')
    for key,v in obj.model_dump().items():
        if isinstance(v,Decimal):out[key]=format(v.normalize(),'f')
    if kind == 'leave' and out.get('proof_id') is None:
        out.pop('proof_id', None)
    if out.get('note') is None:out.pop('note',None)
    if kind == 'makeup' and not out.get('correct_existing'):
        out.pop('correct_existing', None)
    if kind == 'makeup' and out.get('out_date') is None:
        out.pop('out_date', None)
        out.pop('out_time', None)
    if kind == 'makeup' and out.get('work_date') is None:
        out.pop('work_date',None)
    if kind == 'makeup':
        for field in ('time_occurrence', 'out_time_occurrence'):
            if out.get(field) is None:
                out.pop(field)
    return out

def payload_hash(kind,title,detail,employee_id):
    raw=json.dumps({'kind':kind,'title':title,'detail':detail,'employee_id':employee_id},ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()

def retry_key(user_id,client_id,digest,today):
    if client_id is not None:
        try:client_id=str(UUID(client_id))
        except (ValueError,TypeError,AttributeError):raise ValueError('申请标识无效，请关闭表单后重新发起')
        token=f'{user_id}:{client_id}'
        prefix='myreq:v1:'
    else:
        token=f'{user_id}:{today}:{digest}';prefix='myreq:legacy:'
    return prefix+hashlib.sha256(token.encode()).hexdigest(),client_id

def lock_key(key):return int.from_bytes(hashlib.sha256(('employee-request:'+key).encode()).digest()[:8],byteorder='big',signed=True)
