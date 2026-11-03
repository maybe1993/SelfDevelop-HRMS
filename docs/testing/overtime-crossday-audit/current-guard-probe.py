"""只核对当前纯函数守卫和按考勤归属日分组，不声称跨日已接入。"""
import json
from datetime import date,timedelta
from app.services.attendance_calc import PunchRow,build_punches_by_employee,pair_punches
from app.services.attendance_rules import Shift,ShiftSegment
from app.services.overtime_intervals import calculate
base=date(2026,11,3)
rows=[PunchRow(base,'punch_in',1320,employee_id=1),PunchRow(base,'punch_out',1560,employee_id=1),PunchRow(base+timedelta(days=1),'punch_in',540,employee_id=1),PunchRow(base+timedelta(days=1),'punch_out',1080,employee_id=1)]
groups=build_punches_by_employee(rows)
assert pair_punches(groups[(1,base)])==(1320,1560)
assert pair_punches(groups[(1,base+timedelta(days=1))])==(540,1080)
# 合并两天再取最早/最晚会得到另一个错误区间，必须保留分组边界。
assert pair_punches(rows)==(540,1560)
messages=[]
for spans,cards,shift in [([(1320,1560)],groups[(1,base)],Shift('DAY','日班',(ShiftSegment(540,1080),))), ([(1320,1380)],[PunchRow(base,'punch_in',1320),PunchRow(base,'punch_out',1380)],Shift('NIGHT','夜班',(ShiftSegment(1320,1860),)))]:
 try:calculate(spans,cards,shift,'work')
 except ValueError as exc:messages.append(str(exc))
 else:raise AssertionError('当前跨日守卫不应放行')
assert len(messages)==2
print(json.dumps({'status':'PASS / LIMITED-SCOPE','scope':'当前纯函数守卫与分组核对，非跨日功能验收','grouped_start_day':[1320,1560],'grouped_next_day':[540,1080],'unsafe_combined_pair':[540,1560],'crossday_guards_observed':messages},ensure_ascii=False,indent=2))
