"""按原来源分配待扣款；工资计税由原缴费月/工资方案依据另行核对。"""
from decimal import Decimal
from app.services.annual_payment_ledger import checked_period
from app.services.annual_payment_projection import AnnualPaymentError, _amount

CATEGORIES={'attendance','social_insurance','housing_fund'}
TAX_TREATMENTS={'attendance_pre_tax','attendance_after_tax','contribution_month'}
FIELDS={'source_id','period','category','amount','label','order','tax_treatment','tax_source_token'}


def checked_component(row):
    if not isinstance(row,dict) or set(row)!=FIELDS:
        raise AnnualPaymentError('待扣款来源不完整，请先核对原工资依据')
    checked_period(row['period'])
    if (not isinstance(row['source_id'],str) or not row['source_id'].strip() or not 1<=len(row['source_id'])<=128
            or not isinstance(row['label'],str) or not row['label'].strip() or len(row['label'])>200
            or type(row['order']) is not int or not -1000000<=row['order']<=1000000
            or not isinstance(row['category'],str) or row['category'] not in CATEGORIES
            or not isinstance(row['tax_treatment'],str) or row['tax_treatment'] not in TAX_TREATMENTS):
        raise AnnualPaymentError('待扣款的项目、顺序或来源无法核对')
    if ((row['category']=='attendance') != row['tax_treatment'].startswith('attendance_')):
        raise AnnualPaymentError('考勤扣款和个人缴费的计税来源不能混用')
    token=row['tax_source_token']
    if not isinstance(token,str) or len(token)!=64 or any(c not in '0123456789abcdef' for c in token):
        raise AnnualPaymentError('待扣款缺少已核对的计税来源，请先核对工资方案或原缴费月份')
    try:
        amount=Decimal(row['amount']) if isinstance(row['amount'],str) else row['amount']
        _amount(amount,'待扣款')
        if amount!=amount.quantize(Decimal('.01')):raise ValueError()
    except (ValueError,TypeError,ArithmeticError):
        raise AnnualPaymentError('待扣款金额须是已核对到分的非负数') from None
    return {**row,'amount':format(amount,'.2f')}


def allocate_components(period,available_pay,outstanding,current):
    """旧待扣按月份和原配置顺序在前，本期扣款在后；余额保留原来源。

    个人缴费在原缴费月核对计税，扣回垫付款不重新生成缴费或计税扣除。
    本函数只分配可扣金额，不计算个税、不生成实际缴费记录。
    """
    checked_period(period)
    _amount(available_pay,'本期可扣工资')
    if available_pay!=available_pay.quantize(Decimal('.01')):
        raise AnnualPaymentError('本期可扣工资须先核对到分')
    if not isinstance(outstanding,list) or not isinstance(current,list):
        raise AnnualPaymentError('待扣款清单不完整')
    old=[checked_component(row) for row in outstanding]
    new=[checked_component(row) for row in current]
    ids=[r['source_id'] for r in old+new]
    if len(set(ids))!=len(ids):raise AnnualPaymentError('同一笔扣款来源出现多次，本次未重复扣回')
    if any(r['period']>=period for r in old) or any(r['period']!=period for r in new):
        raise AnnualPaymentError('待扣款的原月份或本期月份不一致，请先核对顺序')
    available=available_pay;applied=[];remaining=[]
    for row in sorted(old,key=lambda r:(r['period'],r['order'],r['source_id']))+sorted(new,key=lambda r:(r['order'],r['source_id'])):
        amount=Decimal(row['amount']);take=min(available,amount);available-=take
        applied.append(dict(source=row,applied=format(take,'.2f')))
        if amount>take:remaining.append({**row,'amount':format(amount-take,'.2f')})
    return dict(applied=applied,outstanding=remaining,applied_total=format(available_pay-available,'.2f'),
                carry_total=format(sum((Decimal(r['amount']) for r in remaining),Decimal(0)),'.2f'),
                remaining_pay=format(available,'.2f'))
