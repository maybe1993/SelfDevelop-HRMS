"""合并已经核对的出勤时段；归属日期和审批来源由调用方先核对。

没有完整打卡区间时，不推定剩余时间在岗。这里仅处理有效时间覆盖，
不启用规则、不写日报、不结账，也不改原打卡或加班。
"""
from app.services.overtime_intervals import merge, subtract


ALGORITHM = 'public-attendance-coverage-v1'


def normalized(spans):
    try:
        values=list(spans)
        if any(not isinstance(span,(list,tuple)) or len(span)!=2
               or any(type(value) is not int for value in span)
               or span[0]>=span[1] for span in values):
            raise ValueError()
        return merge(values)
    except (TypeError,ValueError):
        raise ValueError('出勤时段无法核对，请先核对原始时刻和归属日期') from None


def intersect(left,right):
    return merge((max(a,x),min(b,y)) for a,b in left for x,y in right
                 if max(a,x)<min(b,y))


def minutes(spans):
    return sum(b-a for a,b in spans)


def approved_coverage(spans,*,punch_required,punch_start=None,punch_end=None):
    """要求打卡时只认对应用途的完整区间；不自动折算跨日时刻。"""
    approved=normalized(spans)
    if type(punch_required) is not bool:
        raise ValueError('请明确公出是否需要打卡')
    if not punch_required or not approved:
        return dict(intervals=approved,missing_punch=False)
    if any(value is not None and type(value) is not int for value in (punch_start,punch_end)):
        raise ValueError('公出打卡时刻无法核对，请先核对原始打卡')
    if punch_start is None or punch_end is None:
        return dict(intervals=[],missing_punch=True)
    punch=normalized([(punch_start,punch_end)])
    return dict(intervals=intersect(approved,punch),missing_punch=False)


def coverage(*,work,punch=(),outings=(),trips=(),exempt_leave=(),deducted_leave=(),punch_exempt=False,outside_work_punch=(),schedule_default=()):
    """公出先按各自打卡要求核对，再与原卡及假别豁免合并。

    只接受有依据的完整打卡区间。单侧打卡应传空区间，其余应出勤
    时间记录为待补依据，不能由批准公出的结束时刻推定已经返回。
    """
    if type(punch_exempt) is not bool:
        raise ValueError('请明确是否已启用打卡豁免')
    work=normalized(work)
    exempt=intersect(work,normalized(exempt_leave))
    deducted=intersect(work,normalized(deducted_leave))
    if intersect(exempt,deducted):
        raise ValueError('豁免与未豁免请假重叠，请先核对，不推定处理顺序')
    leave=merge(exempt+deducted)
    punch=subtract(intersect(work,normalized(punch)),leave)
    outing=subtract(intersect(work,normalized(outings)),leave)
    trip=subtract(intersect(work,normalized(trips)),leave)
    public=merge(outing+trip)
    overlap=intersect(punch,public)
    scheduled = subtract(intersect(work, normalized(schedule_default)),leave)
    accepted=subtract(work,deducted) if punch_exempt else merge(punch+public+exempt+scheduled)
    unproved=subtract(subtract(work,leave),accepted)
    required=[] if punch_exempt else subtract(subtract(work,leave),public)
    net=minutes(work);actual=minutes(accepted)
    if actual+minutes(deducted)+minutes(unproved)!=net:
        raise ValueError('出勤与待核对时间不一致，本次不能保存')
    outside = normalized(outside_work_punch)
    if intersect(outside, work) or (outside and punch_exempt):
        raise ValueError('排班外打卡与班内时段重复，请核对不定时班的原始打卡')
    extra = {}
    if scheduled:extra['schedule_default'] = scheduled
    if outside:
        # 不定时班可在排班时刻以外完成工时，原始工作时段真实保留。
        accepted = merge(accepted + outside)
        punch = merge(punch + outside)
        actual = minutes(accepted)
        extra['outside_work_punch'] = outside
    return dict(
        algorithm=ALGORITHM,scheduled_minutes=net,actual_minutes=actual,
        punch_minutes=minutes(punch),public_minutes=minutes(public),
        punch_public_overlap_minutes=minutes(overlap),
        independent_public_minutes=minutes(subtract(public,punch)),
        outing_trip_overlap_minutes=minutes(intersect(outing,trip)),
        exempt_leave_minutes=minutes(exempt),deducted_leave_minutes=minutes(deducted),
        unproved_minutes=max(0,minutes(unproved)-minutes(outside)),
        intervals=dict(**extra,work=work,punch=punch,outing=outing,trip=trip,public=public,
                       exempt_leave=exempt,deducted_leave=deducted,accepted=accepted,
                       unproved=unproved,normal_punch_required=required),
    )
