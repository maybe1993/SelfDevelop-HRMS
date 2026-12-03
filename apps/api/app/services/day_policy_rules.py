"""跨天归属方案的场景目录、版本切换及范围选择；不访问数据库。"""
from datetime import timedelta
from app.services.rule_versions import digest

# 不把计算能力、工时所属日、额度年度及结算期间混为一个开关。
SCENES={
 'business_day':('业务日划分',['natural_day','fixed_cutoff'],'业务日的零点或固定日切时间，不改原始事件时间。'),
 'schedule':('班次与排班',['schedule_day','start_day','end_day'],'班次记在哪个排班日；工作与休息段仍保留实际日期。'),
 'punch':('打卡与配班',['provided_work_date','by_schedule','natural_day'],'区分事件发生日与考勤归属日，一条卡不能被两班重复使用。'),
 'overtime_approval':('审批加班',['start_day','end_day','natural_split','nearest_shift','nearest_workday_shift','workday_first'],'已接入开始日方案，须与启用审批的加班计时规则一起使用。'),
 'overtime_fixed':('固定加班',['schedule_day','natural_split'],'固定加班与排班绑定，不等同于申请开始日。'),
 'leave_attendance':('请假考勤工时',['schedule_day','natural_split'],'连续请假与排班净工作段求交；不代表额度同日扣减。'),
 'leave_quota':('请假额度与跨年',['actual_year_split','application_year'],'按请假开始日期匹配方案，按实际发生年度分账。额度年度与考勤所属日独立。'),
 'makeup':('补卡目标日期',['schedule_day','natural_day'],'补到哪一班，不能用申请或批准当天代替。'),
 'business_trip':('出差',['schedule_day','natural_split','start_day'],'排班日版本须另行绑定并启用出差单列计时方案；归属本身不计时，不直接增加出勤、加班或工资。'),
 'outing':('外出',['schedule_day','natural_split','start_day'],'排班日版本可另行明确用于外出单列分钟；当前外出申请仅支持当天，不自动放开申请契约。'),
 'exempt':('考勤豁免',['schedule_day','natural_split'],'排班日版本须明确绑定并启用豁免考勤方案，再正常重算；归属本身不改出勤或工资。'),
 'comprehensive_hours':('综合工时与节假日',['schedule_day','natural_split'],'节假日工时拆分与综合工时累计规则分别核对。'),
 'monthly_report':('月报与考勤周期',['natural_month','attendance_period','attribution_day'],'统计期间必须引用已确定的日结果，不能再改一次归属。'),
 'settlement':('工资与调休结转',['attribution_day','approved_at','updated_at','application_start'],'结转期间与工时归属不同，已锁金额不自动改写。'),
}
RANK={'company':0,'department':1,'position':2,'employee':3}
DEFAULTS={'timezone':'Asia/Shanghai','claim_mode':'provided_work_date','day_type_basis':'attribution_day',
          'round_basis':'per_day','period_basis':'attribution_day','conflict_action':'block','boundary_time':'00:00'}
SUPPORTED={'overtime_approval':['start_day'],'schedule':['schedule_day'],'punch':['provided_work_date'],
           'leave_attendance':['schedule_day'],'leave_quota':['actual_year_split'],'makeup':['schedule_day'],'outing':['schedule_day'],'business_trip':['schedule_day'],'exempt':['schedule_day']}


def catalog():
 return [{'key':k,'name':v[0],'methods':v[1],'detail':v[2],
          'consumer_supported':k in SUPPORTED,'supported_methods':SUPPORTED.get(k,[])} for k,v in SCENES.items()]


def validate(value):
 if not isinstance(value,dict):raise ValueError('归属方案资料格式无法核对')
 scene=value.get('scenario');kind=value.get('scope_type');ids=value.get('scope_values')
 if not isinstance(scene,str) or scene not in SCENES or value.get('method') not in SCENES[scene][1]:raise ValueError('请选择该场景支持保存的归属方式')
 if not isinstance(kind,str) or kind not in RANK or not isinstance(ids,list) or any(type(i) is not int or i<1 for i in ids) or len(set(ids))!=len(ids):raise ValueError('适用范围请填写不重复的有效编号')
 if kind=='company':
  if ids:raise ValueError('公司默认方案不能同时填写人员范围')
 elif not ids:raise ValueError('适用范围不能为空；空范围不代表全公司')
 if not isinstance(value.get('name'),str) or not value['name'].strip():raise ValueError('请填写方案名称')
 if value.get('conflict_action')!='block':raise ValueError('冲突只能暂停处理，不能忽略或自动选择')
 from zoneinfo import ZoneInfo,ZoneInfoNotFoundError
 try:ZoneInfo(value.get('timezone',''))
 except (ZoneInfoNotFoundError,TypeError,ValueError):raise ValueError('时区名称无法确认，请核对') from None
 if value.get('claim_mode') not in ('provided_work_date','by_schedule'):raise ValueError('打卡归属依据无法确认')
 if value.get('day_type_basis') not in ('attribution_day','natural_day','schedule_day'):raise ValueError('日类型依据无法确认')
 if value.get('round_basis') not in ('per_day','per_sheet','per_period'):raise ValueError('取整汇总方式无法确认')
 if value.get('period_basis') not in SCENES['settlement'][1]+['natural_month','attendance_period']:raise ValueError('结算期间依据无法确认')
 from datetime import time
 try:
  if len(value.get('boundary_time',''))!=5:raise ValueError()
  time.fromisoformat(value['boundary_time'])
 except (ValueError,TypeError):raise ValueError('日切时间请填写小时:分钟') from None


def supported(value):
 validate(value)
 if value['method'] not in SUPPORTED.get(value['scenario'],[]) or any(value.get(k)!=v for k,v in DEFAULTS.items()):
  raise ValueError('该组合目前仅保存方案，尚未接入计算。请选择场景标明可启用的归属方式，使用上海时区及冲突暂停')


def verify(row):
 validate(row.snapshot)
 if row.effective_to<row.effective_from or digest(row.snapshot)!=row.digest:raise ValueError('归属方案版本无法核对，请联系管理员')


def windows(versions,events):
 """同一方案的新版本从明确开始日接替；过期后不复活被接替的旧版本。"""
 latest={e.version_id:e for e in sorted(events,key=lambda e:e.id)};plans={}
 for row in versions:
  if row.id not in latest:continue
  verify(row);event=latest[row.id]
  if event.action not in ('enabled','stopped'):raise ValueError('归属方案启用记录无法核对')
  plans.setdefault(row.plan_id,[]).append((row,event))
 if set(latest)-{r.id for r in versions}:raise ValueError('归属方案版本引用缺失')
 result=[]
 for entries in plans.values():
  entries.sort(key=lambda pair:(pair[0].effective_from,pair[0].version))
  for i,(row,event) in enumerate(entries):
   end=min(row.effective_to,entries[i+1][0].effective_from-timedelta(days=1)) if i+1<len(entries) else row.effective_to
   if end>=row.effective_from:result.append((row,event,row.effective_from,end))
 return result


def match(value,employee):
 kind=value['scope_type'];ids=value['scope_values']
 return kind=='company' or getattr(employee,{'employee':'id','position':'position_id','department':'department_id'}[kind]) in ids


def choose(active,employee,day,scenario='overtime_approval'):
 entries=[(r,e) for r,e,a,b in active if a<=day<=b and r.snapshot['scenario']==scenario and match(r.snapshot,employee)]
 for rank in RANK.values():
  if sum(RANK[r.snapshot['scope_type']]==rank for r,e in entries)>1:raise ValueError('同一天命中同级的多个归属方案，请先处理冲突')
 return max(entries,key=lambda p:RANK[p[0].snapshot['scope_type']],default=None)
