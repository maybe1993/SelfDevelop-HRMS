"""把已核对的个税资料用于工资；计算、核对和锁定共用同一依据。"""
from datetime import date
from decimal import Decimal, InvalidOperation
import hashlib
import json
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from app.core.employment_dates import employment_day
from app.services.payroll_employment import last_pay_day, explicit_pay_end
from app.models.payroll import TaxLedger
from app.models.payroll_tax_config import PayrollTaxInput, PayrollTaxPolicy
from app.services.payroll_tax import TaxBracket, TaxInput, TaxLedgerState, compute_tax, SPECIAL_DEDUCTION_MONTHLY


class TaxSettlementError(ValueError):
    pass


def amount(value, label, *, maximum=Decimal('999999999999')):
    if isinstance(value, (bool,float)) or value is None:
        raise TaxSettlementError(f'{label}请填写准确的金额')
    try:
        number=Decimal(str(value))
    except (InvalidOperation,ValueError,TypeError):
        raise TaxSettlementError(f'{label}请填写有效金额')
    if not number.is_finite() or number<0 or number>maximum or number!=number.quantize(Decimal('.0001')):
        raise TaxSettlementError(f'{label}需为不小于0的有效金额，最多4位小数')
    return number


def policy_parameters(data):
    if not isinstance(data,dict) or set(data)!={'monthly_threshold','brackets'}:
        raise TaxSettlementError('请完整填写每月减除费用和税率表')
    threshold=amount(data['monthly_threshold'],'每月减除费用')
    rows=data['brackets']
    if not isinstance(rows,list) or not 1<=len(rows)<=20:
        raise TaxSettlementError('请填写完整税率表，最多20档')
    result=[];last=None
    for row in rows:
        if not isinstance(row,dict) or set(row)!={'lower','upper','rate','quick_deduction'}:
            raise TaxSettlementError('每档需填写下限、上限、税率和速算扣除数')
        lower=amount(row['lower'],'税档下限');upper=amount(row['upper'],'税档上限') if row['upper'] is not None else None
        rate=amount(row['rate'],'税率',maximum=Decimal('1'));quick=amount(row['quick_deduction'],'速算扣除数')
        if (last is None and (lower!=0 or quick!=0)) or (upper is not None and upper<=lower):
            raise TaxSettlementError('税率表须从0开始，上限应大于下限，首档速算扣除数为0')
        if last is not None and (last.upper!=lower or rate<last.rate or lower*rate-quick!=lower*last.rate-last.quick_deduction):
            raise TaxSettlementError('税率表需连续、没有重叠或缺口，速算扣除数需与相邻税档一致')
        last=TaxBracket(lower,upper,rate,quick);result.append(last)
    if result[-1].upper is not None:
        raise TaxSettlementError('最后一档上限请选择不设上限')
    return {'monthly_threshold':str(threshold),'brackets':[dict(lower=str(x.lower),upper=str(x.upper) if x.upper is not None else None,rate=str(x.rate),quick_deduction=str(x.quick_deduction)) for x in result]}


BALANCES=('cumulative_income','cumulative_tax_free','cumulative_special_deduction',
          'cumulative_special_additional','cumulative_other_deduction','cumulative_tax_paid')


def input_parameters(data):
    if not isinstance(data,dict) or set(data)!={'tax_method','special_additional','other_deduction','opening'}:
        raise TaxSettlementError('请完整核对本月扣除和年度历史累计资料')
    if data['tax_method']!='resident_cumulative':
        raise TaxSettlementError('请明确确认居民工资薪金累计预扣适用性，其他计税方式尚不支持')
    additional=data['special_additional']
    if not isinstance(additional,dict) or set(additional)!=set(SPECIAL_DEDUCTION_MONTHLY):
        raise TaxSettlementError('请逐项填写本月专项附加扣除，没有的项目请明确填0')
    additional={k:str(amount(v,'专项附加扣除')) for k,v in additional.items()}
    if Decimal(additional['serious_illness'])!=0:
        raise TaxSettlementError('大病医疗不按月预扣，请在年度汇算办理，本处填写0')
    if Decimal(additional['housing_loan_interest'])>0 and Decimal(additional['housing_rent'])>0:
        raise TaxSettlementError('住房贷款利息和住房租金不能在同月重复扣除，请核对')
    opening=data['opening']
    if opening is not None:
        if not isinstance(opening,dict) or set(opening)!=set(BALANCES)|{'months_paid'}:
            raise TaxSettlementError('首次采用或核对旧累计时，请逐项填写历史累计，没有的项目明确填0')
        month=opening['months_paid']
        if isinstance(month,bool) or not isinstance(month,int) or not 0<=month<=12:
            raise TaxSettlementError('历史累计最后处理月份应为0至12，0表示本年尚未处理')
        opening={**{k:str(amount(opening[k],'历史累计金额')) for k in BALANCES},'months_paid':month}
        if Decimal(opening['cumulative_tax_free'])>Decimal(opening['cumulative_income']):
            raise TaxSettlementError('累计免税收入不能超过累计收入')
    return dict(tax_method='resident_cumulative',special_additional=additional,other_deduction=str(amount(data['other_deduction'],'其他依法扣除')),opening=opening)


def employment_months(employee, period):
    year,month=map(int,period.split('-'))
    if not employee.hire_date:
        raise TaxSettlementError('员工入职日期未填写，无法核对任职受雇月份，请先补齐档案')
    if employee.status == 'left' and not employee.leave_date:
        raise TaxSettlementError('已离职员工尚未填写离职日期，请先补齐档案再处理工资')
    first=employment_day(employee.hire_date);end=date(year,month,1)
    if (first.year,first.month)>(year,month):
        raise TaxSettlementError('工资期间早于员工入职月份，请核对')
    try: pay_end = last_pay_day(employee)
    except ValueError as exc: raise TaxSettlementError(str(exc)) from None
    if pay_end is not None and pay_end<end:
        raise TaxSettlementError('本期间员工已离职，请先核对实际发薪和计税期间')
    return month-(first.month if first.year==year else 1)+1


async def months_for_payment(db, employee, period):
    """有明确考勤归属时离职后仍可发薪，累计减除月份只计实际任职。"""
    end = date.fromisoformat(period+'-01')
    try:
        last = last_pay_day(employee)
    except ValueError as exc:
        raise TaxSettlementError(str(exc)) from None
    if last is None or last >= end or not employee.hire_date or not employee.leave_date:
        return employment_months(employee, period)
    from app.services.payroll_attendance_periods import explicitly_covers_employment
    hire = employment_day(employee.hire_date)
    if not await explicitly_covers_employment(db, employee, period, hire, last):
        return employment_months(employee, period)
    last_employed = min(end, employment_day(employee.leave_date))
    if hire > last_employed:
        raise TaxSettlementError('任职日期无法核对，请先检查员工档案。')
    if last_employed.year < end.year:
        return 0
    return last_employed.month - (hire.month if hire.year == end.year else 1) + 1


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()


def money_text(value):
    # 数据库金额固定4位，计算结果通常2位；依据比较须比较数值，不能误判精度表示。
    return format(Decimal(str(value)).normalize(),'f')


async def basis(db,employee,period):
    row=(await db.execute(select(PayrollTaxInput).where(PayrollTaxInput.employee_id==employee.id,
        PayrollTaxInput.period==period).order_by(PayrollTaxInput.version.desc()).limit(1))).scalar_one_or_none()
    if row is None:
        raise TaxSettlementError(f'员工「{employee.name}」的{period}个税资料尚未核对，请在工资个税设置中补齐')
    policy=await db.get(PayrollTaxPolicy,row.policy_id)
    if policy is None or policy.effective_from>date.fromisoformat(period+'-01'):
        raise TaxSettlementError('采用的个税参数尚未生效或不存在，请核对')
    parameters=policy_parameters(policy.parameters);inputs=input_parameters(row.parameters)
    ledger=(await db.execute(select(TaxLedger).where(TaxLedger.employee_id==employee.id,
        TaxLedger.tax_year==int(period[:4])).execution_options(populate_existing=True))).scalar_one_or_none()
    prior={'id':ledger.id,'version':ledger.version,'values':{k:str(getattr(ledger,k)) for k in BALANCES},
           'months_paid':ledger.months_paid,'basis':ledger.tax_basis} if ledger else None
    trusted=bool(ledger and isinstance(ledger.tax_basis,dict) and ledger.tax_basis.get('version')==1 and ledger.cumulative_tax_free is not None)
    from app.services.payroll_tax_generation_store import current_tax_generation
    generation = await current_tax_generation(db, ledger) if ledger else None
    if generation is not None:
        from app.services.payroll_tax_generation_replay import generation_opening, verified_entries
        await verified_entries(db, ledger, generation)
        opening = generation_opening(generation, period)
    elif trusted:
        opening={k:str(getattr(ledger,k)) for k in BALANCES};opening['months_paid']=ledger.months_paid
    else:
        opening=inputs['opening']
        if opening is None:
            raise TaxSettlementError('本年历史累计尚未核对，请明确填写期初累计；没有历史也须逐项确认0')
        if ledger:
            for k in BALANCES:
                if k!='cumulative_tax_free' and Decimal(opening[k])!=getattr(ledger,k):
                    raise TaxSettlementError('填写的历史累计与原台账不一致，请先完成历史对账，不覆盖原数值')
            if opening['months_paid']!=ledger.months_paid:
                raise TaxSettlementError('历史累计月份与原台账不一致，请先核对')
    if opening['months_paid']>int(period[5:7]):
        raise TaxSettlementError('本年已有较晚期间累计，不能倒序锁定较早工资；请核对历史期间')
    months=await months_for_payment(db,employee,period)
    state=TaxLedgerState(tax_year=int(period[:4]),**{k:Decimal(opening[k]) for k in BALANCES})
    data=dict(version=1,input_id=row.id,input_version=row.version,input_digest=digest(row.parameters),
        policy_id=policy.id,policy_digest=digest(parameters),policy_source=policy.source,period=period,
        employee_id=employee.id,employment=dict(hire=str(employee.hire_date),leave=str(employee.leave_date),months=months, **({'last_pay_date':str(employee.last_pay_date)} if explicit_pay_end(employee) else {})),
        ledger_before=prior,opening=opening)
    return data,state,parameters,inputs


async def calculate(db,employee,period,summary,*,absence_basis=None,annual_adjustment=None):
    data,state,parameters,inputs=await basis(db,employee,period)
    annual_proof=getattr(summary,'annual_payroll_basis',None)
    if annual_adjustment is None and annual_proof is not None:
        from app.services.annual_payment_ledger import check_basis
        try:
            check_basis(annual_proof)
            annual_adjustment=annual_proof['sources']['tax_adjustment']
        except (KeyError,TypeError,ValueError):raise TaxSettlementError('年度工资的计税依据不完整，请重新试算') from None
    if annual_adjustment is not None:
        absence_basis=None
    else:
        absence_basis=absence_basis or getattr(summary,'absence_payroll_basis',None)
    gross=summary.gross_pay
    adjustment=annual_adjustment if annual_adjustment is not None else absence_basis
    if adjustment is not None:
        try:
            reduction=Decimal(adjustment['result']['tax_income_reduction'])
            if not reduction.is_finite() or not 0<=reduction<=gross:raise ValueError()
        except (KeyError,TypeError,ValueError,ArithmeticError):
            raise TaxSettlementError('旷工扣款的计税依据无法核对，请重新试算') from None
        gross-=reduction
        data['annual_wage_adjustment' if annual_adjustment is not None else 'absence_wage_adjustment']=dict(amount=money_text(reduction),payroll_gross=money_text(summary.gross_pay),
            tax_income=money_text(gross),**({} if annual_adjustment is not None else dict(absent_minutes=absence_basis['absent_minutes'])))
    free=gross-summary.taxable_income
    if free<0:
        raise TaxSettlementError('计税收入大于应发收入，请核对薪资项是否重复计税')
    inp=TaxInput(income=gross,tax_free_income=free,special_deduction=summary.si_employee+summary.hf_employee,
        special_additional={k:Decimal(v) for k,v in inputs['special_additional'].items()},
        other_deduction=Decimal(inputs['other_deduction']),month_index=data['employment']['months'])
    brackets=tuple(TaxBracket(Decimal(x['lower']),Decimal(x['upper']) if x['upper'] is not None else None,
        Decimal(x['rate']),Decimal(x['quick_deduction'])) for x in parameters['brackets'])
    result=compute_tax(inp,state,monthly_threshold=Decimal(parameters['monthly_threshold']),brackets=brackets,
                       allow_zero_employment_months=data['employment']['months']==0)
    data.update(month_tax=money_text(result.month_tax),explanation={k:money_text(v) for k,v in result.to_dict().items()},
        after={k:money_text(getattr(result.ledger_after,k)) for k in BALANCES})
    return result.month_tax,data


async def validate_locked_basis(db,employee,detail,period):
    if not isinstance(detail.tax_snapshot,dict) or detail.tax_snapshot.get('version')!=1:
        raise TaxSettlementError('旧工资草稿没有完整个税依据，请核对个税资料并重新试算后再锁定')
    tax,current=await calculate(db,employee,period,detail)
    if current!=detail.tax_snapshot or tax!=detail.tax:
        raise TaxSettlementError('试算后个税资料、员工档案或累计已变化，请重新试算并核对后再锁定')


async def accumulate(db,task,details):
    for detail in details:
        snap=detail.tax_snapshot
        if not isinstance(snap,dict) or snap.get('version')!=1 or Decimal(snap['month_tax'])!=detail.tax:
            raise TaxSettlementError('工资单个税与计算依据无法核对，请重新试算')
        from app.services.payroll_tax_generation_store import current_tax_generation
        ledger = await db.scalar(select(TaxLedger).where(TaxLedger.employee_id == detail.employee_id,
            TaxLedger.tax_year == int(task.period[:4])).with_for_update().execution_options(populate_existing=True))
        generation = await current_tax_generation(db, ledger) if ledger else None
        if generation is not None:
            from app.services.payroll_tax_generation_replay import apply_tax_generation, replay_tax_at_position
            if (snap['ledger_before']['id'], snap['ledger_before']['version']) != (ledger.id, ledger.version):
                raise TaxSettlementError('个税累计已变化，请重新试算。')
            entries = await replay_tax_at_position(db, generation.snapshot['entries'], detail)
            await apply_tax_generation(db, ledger, entries, cause_detail_id=detail.id)
            continue
        values={k:Decimal(snap['after'][k]) for k in BALANCES}
        stmt=insert(TaxLedger).values(employee_id=detail.employee_id,tax_year=int(task.period[:4]),**values,
            months_paid=int(task.period[5:7]),tax_basis=dict(version=1,period=task.period,input_id=snap['input_id']))
        stmt=stmt.on_conflict_do_update(constraint='uq_tax_ledger_emp_year',set_={**values,
            'months_paid':int(task.period[5:7]),'tax_basis':dict(version=1,period=task.period,input_id=snap['input_id']),
            'version':TaxLedger.version+1})
        await db.execute(stmt)
