"""公出、打卡和豁免的有效时间；本文件只在服务器运行。"""
import pytest
from app.services.public_attendance_intervals import coverage,approved_coverage

WORK=[(540,720),(780,1080)]


def test_full_punch_and_overlapping_public_do_not_add_extra_hours():
    value=coverage(work=WORK,punch=[(540,1080)],outings=[(840,900)],trips=[(870,960)])
    assert value['actual_minutes']==480
    assert value['public_minutes']==120 and value['punch_public_overlap_minutes']==120
    assert value['outing_trip_overlap_minutes']==30 and value['independent_public_minutes']==0


def test_public_covers_first_hour_but_one_card_does_not_prove_remaining_day():
    value=coverage(work=WORK,outings=[(540,600)])
    assert value['actual_minutes']==60 and value['unproved_minutes']==420
    assert value['intervals']['normal_punch_required']==[[600,720],[780,1080]]


@pytest.mark.parametrize('punch,public',[( [(600,1080)],[(540,600)] ),( [(540,1020)],[(1020,1080)] )])
def test_public_fills_only_proven_boundary(punch,public):
    value=coverage(work=WORK,punch=punch,outings=public)
    assert value['actual_minutes']==480 and value['unproved_minutes']==0


def test_whole_day_public_needs_no_invented_clock_pair():
    value=coverage(work=WORK,trips=[(0,1440)])
    assert value['actual_minutes']==480 and value['intervals']['normal_punch_required']==[]


def test_leave_and_exemption_union_retains_only_nonexempt_deduction():
    value=coverage(work=WORK,punch=[(540,1080)],outings=[(0,1440)],
                   exempt_leave=[(840,900)],deducted_leave=[(900,960)])
    assert value['actual_minutes']==420 and value['deducted_leave_minutes']==60
    assert value['exempt_leave_minutes']==60 and value['public_minutes']==360
    assert value['unproved_minutes']==0


def test_punch_exemption_does_not_double_count_public_or_leave():
    value=coverage(work=WORK,outings=[(540,660)],trips=[(600,720)],
                   exempt_leave=[(840,900)],deducted_leave=[(900,960)],punch_exempt=True)
    assert value['actual_minutes']==420 and value['unproved_minutes']==0


def test_rest_shift_does_not_gain_hours_from_public_or_punches():
    value=coverage(work=[],punch=[(540,1080)],outings=[(540,1080)],trips=[(0,1440)])
    assert value['scheduled_minutes']==value['actual_minutes']==value['unproved_minutes']==0


def test_night_shift_uses_already_assigned_axis_and_removes_break():
    value=coverage(work=[(1320,1500),(1530,1800)],punch=[(1380,1800)],
                   outings=[(1320,1440)],trips=[(1410,1560)])
    assert value['actual_minutes']==450 and value['unproved_minutes']==0
    assert value['public_minutes']==210 and value['outing_trip_overlap_minutes']==30


def test_duplicate_order_and_outside_schedule_do_not_change_answer():
    a=coverage(work=WORK,punch=[(600,1080)],outings=[(500,600),(540,600),(540,600)])
    b=coverage(work=list(reversed(WORK)),punch=[(600,1080)],outings=[(540,600),(500,600)])
    assert a==b and a['actual_minutes']==480


@pytest.mark.parametrize('start,end',[(None,1080),(540,None),(None,None)])
def test_required_public_missing_card_does_not_fill_attendance(start,end):
    result=approved_coverage([(540,600)],punch_required=True,punch_start=start,punch_end=end)
    assert result=={'intervals':[],'missing_punch':True}


def test_required_public_counts_only_approved_and_punched_intersection():
    result=approved_coverage([(1320,1560)],punch_required=True,punch_start=1380,punch_end=1600)
    assert result=={'intervals':[[1380,1560]],'missing_punch':False}


def test_no_punch_requirement_accepts_approval_but_does_not_prove_other_hours():
    result=approved_coverage([(540,600)],punch_required=False)
    assert result=={'intervals':[[540,600]],'missing_punch':False}
    assert coverage(work=WORK,outings=result['intervals'])['unproved_minutes']==420


@pytest.mark.parametrize('spans',[[[1,1]],[[2,1]],[[True,2]],[[1,'2']],[[1,2,3]],None])
def test_invalid_time_is_rejected_instead_of_becoming_zero(spans):
    with pytest.raises(ValueError):coverage(work=WORK,outings=spans)


def test_reversed_crossday_punch_is_not_automatically_assigned_to_tomorrow():
    with pytest.raises(ValueError):approved_coverage([(1320,1560)],punch_required=True,punch_start=1320,punch_end=120)


@pytest.mark.parametrize('start,end',[(None,'18:00'),(True,None)])
def test_invalid_present_card_is_not_hidden_by_other_missing_card(start,end):
    with pytest.raises(ValueError):approved_coverage([(540,600)],punch_required=True,punch_start=start,punch_end=end)


def test_conflicting_exempt_and_deducted_leave_requires_review():
    with pytest.raises(ValueError):coverage(work=WORK,exempt_leave=[(840,900)],deducted_leave=[(870,930)])
