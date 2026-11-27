"""公出固定参数的独立只读试算；不写实际考勤、版本或业务来源。"""
from app.services import public_outing_versions
from app.services.rule_versions import digest

ALGORITHM='public-outing-minute-trial-v1'
MESSAGE='按员工、排班日期及所选公出类型分别试算：先封顶、再向下取整，起算是门槛，取整后不足门槛仍计0。仅汇总本次日期，未启用版本、未计入实际考勤或工资；打卡要求、休息日及跨夜班计时未接入。'

def parameters(settings):
    values={k:settings[k] for k in ('min_minutes','step_minutes','max_minutes')}
    for k,lo,hi in [('min_minutes',0,10080),('step_minutes',1,1440),('max_minutes',0,10080)]:
        v=values[k]
        if v is not None and (type(v) is not int or not lo<=v<=hi):raise ValueError('试算分钟参数无法核对，请另存有效核对版本')
    if values['max_minutes'] is not None and values['max_minutes']<(values['min_minutes'] or 0):
        raise ValueError('最大分钟小于最小分钟，请HR重新核对并另存版本；原保存内容未改写')
    return values

def calculate(raw,settings):
    values=parameters(settings)
    if type(raw) is not int or raw<0:raise ValueError('候选分钟无法核对')
    minimum=values['min_minutes'] or 0;maximum=values['max_minutes'];step=values['step_minutes']
    limited=raw if maximum is None else min(raw,maximum)
    rounded=limited if step is None else limited//step*step
    passed=raw>=minimum and rounded>=minimum
    final=rounded if passed else 0
    reason='候选不足起算门槛' if raw<minimum else '取整后不足起算门槛' if rounded<minimum else '按固定参数试算完成'
    return dict(candidate_minutes=raw,after_cap_minutes=limited,after_step_minutes=rounded,trial_minutes=final,
                reduced_minutes=raw-final,threshold_met=passed,reason=reason)

async def preview(db,*,business_type,**kwargs):
    if business_type not in ('outing','business_trip'):raise ValueError('请明确选择外出或出差类型')
    result=await public_outing_versions.preview_coverage(db,business_type=business_type,**kwargs)
    settings=parameters(result['source_settings'])
    for row in result['items']:
        for day in row['days']:
            day['minute_trial']=calculate(day['candidate_minutes'],settings) if day['status']=='ready' else None
        row['trial_total_minutes']=sum(d['minute_trial']['trial_minutes'] for d in row['days']) if row['status']=='ready' else None
    result.update(trial_only=True,algorithm=ALGORITHM,business_type=business_type,trial_parameters=settings,message=MESSAGE)
    result['input_digest']=digest(dict(coverage=result['input_digest'],algorithm=ALGORITHM,business_type=business_type,parameters=settings,items=result['items']))
    return result
