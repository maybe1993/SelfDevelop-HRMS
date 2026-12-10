"""按缺勤发生日计薪的合成边界；仅在服务器运行，不代表实际工资验收。"""
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace as NS

import pytest

from app.services.absence_payroll import prepare
from app.services.payroll_calc import PayrollRuleError, SalaryItem, run_payroll
from app.services.payroll_employment import period_fields
from app.services.payroll_inputs import aggregate_attendance
from app.services.payroll_rate_segments import apply_segments, explanation, rate_status, salary_basis
from app.services.payroll_segment_proration import AMOUNT, POLICY, uses_proportional_income
from app.services.secondment import Segment
from app.services.secondment_payroll import _automatic, _fixed_weights
from tests.test_payroll_dst_attendance import row
from tests.test_payroll_inputs import Profile


START, END = date(2026,11,1),date(2026,11,30)
RATIO = SalaryItem(code='BASE',name='按出勤固定工资',formula='base_salary * attendance_factor')


def employee(*, hire=date(2026,1,1), leave=None, pay=None):
    def instant(day): return datetime.combine(day,datetime.min.time(),tzinfo=timezone.utc) if day else None
    return NS(hire_date=instant(hire),leave_date=instant(leave),last_pay_date=instant(pay))


def profile(day, amount, ident=1):
    return NS(id=ident,effective_from=day,status='active',monthly_salary=D(amount),annual_salary=None)


def calculate(rows, profiles, *, person=None, start=START, end=END, month='2026-11', explicit=False):
    person = person or employee()
    before = deepcopy([vars(r) for r in rows])
    window = NS(start=start,end=end,basis={'explicit':True} if explicit else None)
    fields = period_fields(Profile(monthly_salary=profiles[-1].monthly_salary),aggregate_attendance(rows),month,person,window)
    basis = salary_basis(person,profiles,rows,start,end,pay_month=month if explicit else None)
    result = apply_segments(fields,basis,explicit_period=explicit)
    assert [vars(r) for r in rows] == before
    return result,basis


def legacy(day, actual=480): return row(480,actual,day=day,modern=False)


@pytest.mark.parametrize('missing,expected',[(None,'9000'),(3,'8800'),(13,'8750')])
def test_twenty_ordinary_days_charge_half_day_at_its_effective_salary(missing,expected):
    days = [START+timedelta(days=n) for n in range(20)]
    rows = [legacy(day,240 if n == missing else 480) for n,day in enumerate(days)]
    fields,basis = calculate(rows,[profile(date(2026,1,1),'8000'),profile(days[10],'10000',2)])
    assert run_payroll([RATIO],fields).gross_pay == D(expected)
    assert fields['actual_minutes'] == 9600-(240 if missing is not None else 0)
    assert basis['day_salary_proration']['mode'] == 'whole'


def test_same_rate_full_month_preserves_rounding_and_each_formula_measure():
    second = START + timedelta(days=1)
    rows = [legacy(START), row(240,120,day=second,standard=240,modern=False)]
    profiles = [profile(date(2026,1,1),'8700'), profile(second,'8700',2)]
    fields,basis = calculate(rows,profiles)
    assert basis['day_salary_proration']['preserve_formula_rounding'] is True
    assert fields['attendance_factor'] == D('.8333')
    assert run_payroll([RATIO],fields).gross_pay == D('7249.71')
    days = SalaryItem('BASE','按天数计薪','base_salary * actual_days / standard_days')
    assert run_payroll([days],fields).gross_pay == D('8700')
    statistics = SalaryItem('STAT','原统计份额',RATIO.formula,'statistical')
    income = SalaryItem('BASE','实际收入','STAT')
    assert run_payroll([statistics,income],fields).gross_pay == D('7249.71')


@pytest.mark.parametrize('hire,leave,days',[(date(2026,11,16),None,range(16,31)),
    (date(2026,1,1),date(2026,11,15),range(1,16))])
def test_first_or_last_month_uses_employed_calendar_gross_then_21_75_absence(hire,leave,days):
    rows = [legacy(date(2026,11,n),240 if n == min(days) else 480) for n in days]
    fields,basis = calculate(rows,[profile(date(2026,1,1),'8000')],person=employee(hire=hire,leave=leave))
    assert basis['day_salary_proration']['mode'] == 'partial'
    assert run_payroll([RATIO],fields).gross_pay == D('3816.09')
    # 纯固定和小时公式继续按原字段执行，不被本次按出勤规则替换。
    assert run_payroll([SalaryItem('PURE','纯固定','base_salary')],fields).gross_pay == D('8000')
    hourly = run_payroll([SalaryItem('HOUR','小时工资','actual_minutes / 60 * hourly_rate')],fields)
    assert hourly.gross_pay == (D(6960)/60*fields['hourly_rate']).quantize(D('.01'))


@pytest.mark.parametrize('half,expected',[(False,'8000'),(True,'7816.09')])
def test_continuation_is_paid_once_and_absence_can_be_corrected(half,expected):
    person = employee(leave=date(2026,11,15),pay=END)
    rows = [legacy(date(2026,11,n),240 if half and n == 3 else 480) for n in range(1,16)]
    fields,basis = calculate(rows,[profile(date(2026,1,1),'8000')],person=person)
    assert basis['day_salary_proration']['mode'] == 'partial'
    assert run_payroll([RATIO],fields).gross_pay == D(expected)
    assert fields['actual_minutes'] == 7200-(240 if half else 0)
    assert max(r.work_date for r in rows) == date(2026,11,15)
    if half:
        corrected = deepcopy(rows)
        corrected[2].actual_minutes = 480
        restored,_ = calculate(corrected,[profile(date(2026,1,1),'8000')],person=person)
        assert run_payroll([RATIO],restored).gross_pay == D('8000')
        assert rows[2].actual_minutes == 240


@pytest.mark.parametrize('missing,expected',[(None,'3200'),(0,'2800'),(1,'2600')])
def test_cross_month_termination_tail_keeps_21_75_and_day_salary(missing,expected):
    days = [date(2026,11,n) for n in (26,29,30)]
    rows = [legacy(day,240 if n == missing else 480) for n,day in enumerate(days)]
    fields,basis = calculate(rows,[profile(date(2026,1,1),'17400'),profile(days[1],'26100',2)],
        person=employee(leave=END,pay=END),start=date(2026,11,26),end=date(2026,12,25),month='2026-12',explicit=True)
    assert basis['day_salary_proration']['mode'] == 'tail'
    assert run_payroll([RATIO],fields).gross_pay == D(expected)
    assert run_payroll([SalaryItem('PURE','纯固定尾款','base_salary')],fields).gross_pay == D('3200')


@pytest.mark.parametrize('allow_negative',[False,True])
def test_single_day_absence_exceeding_employed_pay_never_creates_debt_or_negative_income(allow_negative):
    fields,_ = calculate([legacy(END,0)],[profile(date(2026,1,1),'8000')],person=employee(hire=END))
    with pytest.raises(PayrollRuleError,match='应发266.67元，考勤扣款367.82元，超过可发101.15元'):
        run_payroll([SalaryItem('BASE','按出勤固定工资',RATIO.formula,allow_negative=allow_negative)],fields)


def test_other_deductions_exceeding_available_income_pause_for_review():
    fields,_ = calculate([legacy(START,240)],[profile(date(2026,1,1),'8000')])
    with pytest.raises(PayrollRuleError,match='超过可发1000.00元'):
        run_payroll([RATIO,SalaryItem('DEDUCT','明确扣款','5000','deduction')],fields)


def test_partial_month_complex_income_does_not_silently_drop_the_absence_deduction():
    fields,_ = calculate([legacy(date(2026,11,16),240)],[profile(date(2026,1,1),'8000')],
        person=employee(hire=date(2026,11,16)))
    with pytest.raises(PayrollRuleError,match='首月复杂项目.*先核对'):
        run_payroll([SalaryItem('BASE','首月复杂项目','base_salary * MAX(attendance_factor, 0)')],fields)


@pytest.mark.parametrize('half_before,expected',[(True,'10875'),(False,'8700')])
def test_complete_cross_month_cycle_uses_absence_day_salary(half_before,expected):
    days = [date(2026,10,31),date(2026,11,2)]
    rows = [legacy(days[0],240 if half_before else 480),legacy(days[1],480 if half_before else 240)]
    fields,basis = calculate(rows,[profile(date(2026,1,1),'8700'),profile(days[1],'17400',2)],
        start=date(2026,10,26),end=date(2026,11,25),explicit=True)
    assert basis['day_salary_proration']['mode'] == 'whole'
    assert run_payroll([RATIO],fields).gross_pay == D(expected)


def two_rate_fields():
    rows = [legacy(START,240),legacy(START+timedelta(days=1))]
    return calculate(rows,[profile(date(2026,1,1),'8700'),profile(START+timedelta(days=1),'17400',2)])[0]


@pytest.mark.parametrize('formula',[
    'base_salary * attendance_factor', 'ROUND((base_salary * attendance_factor), 2)',
    'base_salary * actual_days / standard_days', 'base_salary / standard_days * actual_days',
    'base_salary * (actual_days / standard_days)',
    'IF(actual_minutes > 0, base_salary * attendance_factor, 0)'])
def test_clear_proportional_subexpressions_use_saved_day_amount(formula):
    assert run_payroll([SalaryItem('BASE','按出勤固定工资',formula)],two_rate_fields()).gross_pay == D('10875')


def test_statistical_values_keep_explicit_formula_but_income_alias_uses_day_salary():
    items = [SalaryItem('REF','原统计月薪','base_salary','statistical'),
        SalaryItem('FACTOR','原统计份额','attendance_factor','statistical'),
        SalaryItem('STAT','原统计乘积','REF * FACTOR','statistical'),
        SalaryItem('BASE','实际收入','STAT')]
    result = run_payroll(items,two_rate_fields())
    assert {i.code:i.amount for i in result.items} == {'REF':D('13050'),'FACTOR':D('.75'),
        'STAT':D('9787.50'),'BASE':D('10875')}
    assert result.gross_pay == D('10875')


def test_unidentifiable_income_requires_review_but_statistic_and_explicit_hourly_are_preserved():
    fields = two_rate_fields()
    with pytest.raises(PayrollRuleError,match='复杂固定工资.*先核对'):
        run_payroll([SalaryItem('BASE','复杂固定工资','base_salary * MAX(attendance_factor, 0)')],fields)
    statistics = SalaryItem('STAT','明确统计','base_salary * MAX(attendance_factor, 0)','statistical')
    hourly = SalaryItem('BASE','小时收入','actual_minutes / 60 * hourly_rate')
    result = run_payroll([statistics,hourly],fields)
    assert result.gross_pay == (D(720)/60*fields['hourly_rate']).quantize(D('.01'))
    branch = SalaryItem('BASE','小时收入','IF(actual_minutes > 0, actual_minutes / 60 * hourly_rate, base_salary * MAX(attendance_factor, 0))')
    assert run_payroll([branch],fields).gross_pay == result.gross_pay
    explicit = SalaryItem('DEDUCT','明确日薪扣款','base_salary / 21.75 * absent_days','deduction')
    assert run_payroll([hourly,explicit],fields).deduction == 0


@pytest.mark.parametrize('items,expected',[
    ([RATIO],True),([SalaryItem('BASE','天数收入','base_salary*actual_days/standard_days')],True),
    ([SalaryItem('BASE','纯固定','base_salary')],False),
    ([SalaryItem('BASE','小时收入','actual_minutes/60*hourly_rate')],False),
    ([SalaryItem('STAT','仅统计',RATIO.formula,'statistical'),SalaryItem('BASE','纯固定','base_salary')],False),
    ([SalaryItem('STAT','统计来源',RATIO.formula,'statistical'),SalaryItem('BASE','实际收入','STAT')],True)])
def test_old_draft_guard_only_targets_income_using_attendance_proportion(items,expected):
    assert uses_proportional_income(items) is expected


@pytest.mark.asyncio
@pytest.mark.parametrize('status',['locked','adjusted'])
async def test_old_locked_salary_is_not_rebuilt_from_current_sources(status):
    class NoDatabase:
        def __getattr__(self,name): raise AssertionError('旧锁单不能重新读取现行工资来源：'+name)
    assert await rate_status(NoDatabase(),NS(status=status),START,END) is None


def test_explanation_adds_only_the_confirmed_notice_for_saved_new_basis():
    _,basis = calculate([legacy(START)],[profile(date(2026,1,1),'8000')])
    assert explanation(NS(salary_rate_basis=basis)) == {'attendance_proration':'by_effective_date','segments':[]}
    old = deepcopy(basis);old.pop('day_salary_proration')
    assert explanation(NS(salary_rate_basis=old)) is None
    _,multi = calculate([legacy(START),legacy(START+timedelta(days=1))],
        [profile(date(2026,1,1),'8000'),profile(START+timedelta(days=1),'10000',2)])
    before = deepcopy(multi)
    shown = explanation(NS(salary_rate_basis=multi))
    assert shown['attendance_proration'] == 'by_effective_date'
    assert set(shown) == {'attendance_proration','workdays','weighted_monthly','segments'}
    assert multi == before


def test_confirmed_absence_counterfactual_deducts_once_at_day_salary():
    rows = [legacy(date(2026,11,n),240 if n == 3 else 480) for n in range(1,16)]
    fields,basis = calculate(rows,[profile(date(2026,1,1),'8000')],person=employee(leave=date(2026,11,15),pay=END))
    fields.update(absent_minutes=D(240),absent_days=D('.5'))
    restored = dict(fields,absent_minutes=D(0),absent_days=D(0),actual_minutes=fields['actual_minutes']+240,
        actual_days=fields['actual_days']+D('.5'),attendance_factor=D(1),**{AMOUNT:D(8000)})
    before = deepcopy((fields,restored,basis))
    evidence = {'digest':'synthetic-closed-attendance','closing_attendance':{'absent_minutes':240}}
    proof = prepare([RATIO],fields,restored,evidence)
    assert proof['result']['ratio_effect'] == '183.91'
    assert proof['result']['explicit_effect'] == '0.00'
    assert proof['result']['gross_pay'] == '7816.09'
    assert run_payroll([RATIO],restored).gross_pay == D('8000')
    assert (fields,restored,basis) == before
    with pytest.raises(PayrollRuleError,match='重复扣款'):
        prepare([RATIO,SalaryItem('ABS','另扣旷工','absent_minutes / 60 * hourly_rate','deduction')],fields,restored,evidence)


@pytest.mark.parametrize('half_before,weights,allocation',[(True,['4350','17400'],['2175','8700']),
    (False,['8700','8700'],['4350','4350'])])
def test_secondment_charge_stays_with_salary_and_department_on_absence_day(half_before,weights,allocation):
    rows = [legacy(START,240 if half_before else 480),legacy(START+timedelta(days=1),480 if half_before else 240)]
    fields,basis = calculate(rows,[profile(date(2026,1,1),'8700'),profile(START+timedelta(days=1),'17400',2)])
    ranges = [Segment(n+1,r.work_date,r.work_date) for n,r in enumerate(rows)]
    amount = run_payroll([RATIO],fields).gross_pay
    line = NS(item_type='income',formula_used=RATIO.formula,amount=amount)
    assert _fixed_weights(basis,ranges,[],attendance_ratio=True) == list(map(D,weights))
    assert _automatic(line,NS(salary_rate_basis=basis),ranges,[]) == list(map(D,allocation))
    assert _fixed_weights(basis,ranges[:1],[],attendance_ratio=True) is None
    damaged = deepcopy(basis);damaged['day_salary_proration']['policy']='unknown'
    assert _automatic(line,NS(salary_rate_basis=damaged),ranges,[]) is None


def test_partial_month_secondment_deducts_only_from_absence_department():
    person = employee(hire=date(2026,11,16))
    rows = [legacy(date(2026,11,n),240 if n == 16 else 480) for n in range(16,31)]
    fields,basis = calculate(rows,[profile(date(2026,1,1),'8000')],person=person)
    ranges = [Segment(1,date(2026,11,16),date(2026,11,20)),Segment(2,date(2026,11,21),END)]
    line = NS(item_type='income',formula_used=RATIO.formula,amount=run_payroll([RATIO],fields).gross_pay)
    allocated = _automatic(line,NS(salary_rate_basis=basis),ranges,[])
    # 沿用原单总额按累计比例分钱，分段合计必须等于已保存的3816.09。
    assert allocated == [D('1149.42'),D('2666.67')]
    assert sum(allocated) == D('3816.09')
    assert _automatic(line,NS(salary_rate_basis=basis),ranges[:1],[]) is None
