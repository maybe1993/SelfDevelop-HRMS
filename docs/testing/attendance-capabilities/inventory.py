"""只读取仓库源码，登记配置字段及直接引用；不将文本命中当作功能生效证明。"""
import ast, hashlib, json, subprocess
from pathlib import Path
root=Path(__file__).resolve().parents[3]
model=root/'apps/api/app/models/attendance.py'
names=['AttendanceShift','HolidayCalendar','AttendanceRule','OvertimeRule','WorkCalendar','AttendanceGroup','PunchMethod','MakeupRule','AttendancePeriod','ExceptionAlertRule','ScheduleCompliance','AttendanceExempt','ComprehensiveHoursRule','OutingRule','LeaveType']
sources=sorted((root/'apps/api/app').rglob('*.py'))
parsed={p:ast.parse(p.read_text()) for p in sources}
rows=[]
for node in parsed[model].body:
 if isinstance(node,ast.ClassDef) and node.name in names:
  fields=[{'field':n.target.id,'line':n.lineno,'definition':ast.get_source_segment(model.read_text(),n)} for n in node.body if isinstance(n,ast.AnnAssign) and isinstance(n.target,ast.Name)]
  refs=[]
  for p,t in parsed.items():
   if '/models/' in str(p):continue
   lines=sorted({n.lineno for n in ast.walk(t) if isinstance(n,ast.Name) and n.id==node.name})
   if lines:refs.append({'file':str(p.relative_to(root)),'lines':lines})
  rows.append({'model':node.name,'line':node.lineno,'fields':fields,'direct_references':refs})
assert len(rows)==len(names)
print(json.dumps({'revision':subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip(),'method':'AST直接引用；需结合实际调用链判断，不证明反射或动态消费者不存在','models':rows,'source_hashes':{str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sources}},ensure_ascii=False,indent=2))
