"""当天可信审批区间与打卡求交；分钟运算，不使用申请小时数反推。"""
from app.services.attendance_calc import pair_punches


def merge(spans):
    result=[]
    for a,b in sorted(spans):
        if b<=a:continue
        if result and a<=result[-1][1]:result[-1][1]=max(b,result[-1][1])
        else:result.append([a,b])
    return result


def subtract(spans,masks):
    result=merge(spans)
    for a,b in merge(masks):
        pieces=[]
        for x,y in result:
            if y<=a or x>=b:pieces.append([x,y])
            else:
                if x<a:pieces.append([x,a])
                if b<y:pieces.append([b,y])
        result=pieces
    return result


def calculate(spans, rows, shift, day_type, selection=None):
    from app.services.punch_selection import conflicting_sides, overtime_boundaries, select_cards

    if any(type(x) is not int or type(y) is not int or not 0<=x<y<=1440 for x,y in spans):
        raise ValueError('审批时段不是有效的当天区间，请先核对')
    if spans and conflicting_sides(rows):
        accepted = []
        for span in merge(spans):
            selected, evidence = select_cards(rows, overtime_boundaries(span, shift, day_type), irregular=shift.irregular)
            _, intervals, _ = _from_selected([span], selected, shift, day_type)
            accepted.extend(intervals)
            if selection is not None:
                selection.append({'interval': span, 'cards': evidence})
        accepted = merge(accepted)
        return sum(y-x for x,y in accepted), accepted, '按各批准时段选择应打时刻最近的卡，再与审批时段求交'

    return _from_selected(spans, rows, shift, day_type)


def _from_selected(spans, rows, shift, day_type):
    a,b=pair_punches(rows)
    if shift.is_cross_day or any(not 0<=p.punch_minute<1440 for p in rows) or (a is not None and b is not None and b<a):
        raise ValueError('审批计时首批只支持当天班次与当天打卡，跨日请先核对')
    if a is None or b is None:return 0,[], '缺少完整上下班打卡，审批加班计0；请先核对打卡'
    actual = [(a,b)]
    if shift.irregular:
        from app.services.irregular_attendance import pairs
        actual, _ = pairs(((r.punch_minute,r.punch_type) for r in rows))
    intersections=merge((max(x,start),min(y,end)) for x,y in spans for start,end in actual)
    # 工作日的工作与休息都不能改算为加班；休息/节假日按批准与打卡交集。
    masks=[(s.start_minute,s.end_minute) for s in shift.segments] if day_type=='work' else []
    accepted=subtract(intersections,masks)
    return sum(y-x for x,y in accepted),accepted,'按当天审批与上下班打卡交集，工作日剔除排班工作和休息时段；重叠不重复计时'
