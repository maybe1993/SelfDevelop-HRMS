"""在服务器发布镜像运行纯函数核对，不连接业务库、不改任何规则。"""
import json
from types import SimpleNamespace
from decimal import Decimal
from app.api.scheduling import _to_shift
from app.services.leave_charge import shift_from_row
from app.services.leave_work_minutes import work_intervals
from app.services.overtime_engine import OvertimeRuleSpec,pick_rule_for_employee
row=SimpleNamespace(code='AUDIT-OFFSET',name='仅函数核对',shift_kind='fixed',segments_json=None,start_minute=540,end_minute=1080,start_day_offset=1,end_day_offset=1,break_start_minute=720,break_end_minute=780)
a=work_intervals(_to_shift(row));b=work_intervals(shift_from_row(row))
assert a!=b
base=dict(code='AUDIT',name='仅函数核对',rule_type='workday',scope_type='department',ratio=Decimal('1.5'))
empty=OvertimeRuleSpec(id=1,scope_values=(),**base)
rules=[OvertimeRuleSpec(id=n,scope_values=(99,),**base) for n in (2,1)]
assert pick_rule_for_employee([empty],employee_id=1,department_id=99,position_id=None) is None
assert pick_rule_for_employee(rules,employee_id=1,department_id=99,position_id=None).id==1
print(json.dumps({'mode':'PURE FUNCTIONS / NO DATABASE','probes':[
 {'name':'同一班次日期偏移转换','result':'DIFFERENT','daily_work_intervals':a,'quota_work_intervals':b,'meaning':'日报转换未使用日期偏移，额度转换使用；不推定用户允许的班次口径'},
 {'name':'加班规则空范围','result':'NO MATCH','meaning':'数据库注释写空=全部，纯函数空范围不命中；尚未接入重算'},
 {'name':'加班规则同级冲突','result':'LOWEST ID','meaning':'取最早ID而非拒绝冲突；尚未接入重算'}]},ensure_ascii=False,indent=2))
