"""可在Mac执行的纯函数核对；集合参考结果不调用被测区间合并/扣段实现。"""
import random,json
from datetime import date
from app.services.overtime_intervals import calculate
from app.services.attendance_calc import PunchRow
from app.services.attendance_rules import Shift,ShiftSegment
rng=random.Random(20261102)
shift=Shift('PURE','合成日班',(ShiftSegment(540,720),ShiftSegment(720,780,'rest'),ShiftSegment(780,1080)))
for n in range(500):
 a,b=sorted(rng.sample(range(1440),2));spans=[sorted(rng.sample(range(1441),2)) for _ in range(rng.randrange(8))];kind=rng.choice(['work','rest','holiday'])
 rows=[PunchRow(date(2026,11,3),'punch_in',a),PunchRow(date(2026,11,3),'punch_out',b)]
 expected={m for x,y in spans for m in range(x,y)} & set(range(a,b))
 if kind=='work':expected-=set(range(540,1080))
 actual,accepted,_=calculate(spans,rows,shift,kind)
 observed={m for x,y in accepted for m in range(x,y)}
 assert actual==len(expected)==len(observed) and observed==expected,(n,spans,kind)
print(json.dumps({'status':'PASS','cases':500,'seed':20261102,'scope':'pure function only; minute-set reference'},ensure_ascii=False))
