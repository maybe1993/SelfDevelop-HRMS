"""按排班日当时的月薪标准折算，不改变显式时薪、日薪扣款或统计金额。"""
from decimal import Decimal

from app.services.payroll_basis import STANDARD_WORKDAYS


POLICY = 'salary-on-attendance-date-v1'
AMOUNT = '_segmented_attendance_pay'
REVIEW = '_segmented_attendance_review'
FORMULA_ROUNDING = '_segmented_attendance_preserve_formula'
GROSS = '_segmented_attendance_gross'
DEDUCTION = '_segmented_attendance_deduction'
ZERO, ONE = Decimal(0), Decimal(1)


def daily_part(day, monthly, daily):
    if not daily.standard_minutes:
        return None
    fraction = daily.fixed_salary.days if daily.fixed_salary is not None else min(ONE,
        max(ZERO, Decimal(daily.actual_minutes)/daily.standard_minutes))
    if daily.fixed_salary is not None:
        absence = min(ONE, fraction+daily.fixed_salary.absence_days)
        normal = min(ONE, fraction+daily.fixed_salary.normal_days)
    else:
        absence = min(ONE, fraction+Decimal(daily.absent_minutes)/daily.standard_minutes)
        extra = daily.absent_minutes+daily.leave_minutes+daily.late_minutes+daily.early_leave_minutes
        normal = min(ONE, fraction+Decimal(extra)/daily.standard_minutes)
    return dict(day=day,monthly=monthly,actual=str(fraction),absence=str(absence),normal=str(normal))


def payment_parts(fields, proof, *, restoration='actual'):
    rows = proof.get('days', [])
    if proof.get('policy') == POLICY and proof.get('mode') == 'multiple_terms':
        from app.services.payroll_insurance import q2
        parts = [payment_parts(fields, term, restoration=restoration) for term in proof['terms']]
        return tuple(sum((q2(pair[i]) for pair in parts), ZERO) for i in (0, 1))
    if proof.get('policy') != POLICY or (not rows and proof.get('mode') != 'partial'):
        return None
    if restoration not in ('actual','absence','normal'):
        raise ValueError('工资出勤分段的核对方式无法识别。')
    lost = sum((Decimal(row['monthly'])*(ONE-Decimal(row[restoration])) for row in rows),ZERO)
    mode = proof.get('mode','whole')
    day_count = (fields or {}).get('standard_workdays', STANDARD_WORKDAYS)
    if mode == 'tail':
        base = sum((Decimal(row['monthly']) for row in rows), ZERO) / STANDARD_WORKDAYS
        return base, lost / STANDARD_WORKDAYS
    if mode == 'partial':
        base = sum((Decimal(part['monthly'])*part['days'] for part in proof['calendar_segments']),ZERO)/proof['calendar_days']
        return base, lost / day_count
    if mode != 'whole': raise ValueError('工资出勤分段的计薪期间无法识别。')
    return sum((Decimal(row['monthly']) for row in rows),ZERO)/Decimal(len(rows)),lost/Decimal(len(rows))


def payment(fields, proof, *, restoration='actual'):
    parts = payment_parts(fields,proof,restoration=restoration)
    return parts[0]-parts[1] if parts is not None else None


def transform(node, amount, bases, factors, shadows, dependencies, unresolved, variables):
    """仅替换能明确找到的月薪×出勤份额；未能识别的乘除关系交回核对。"""
    kind = node[0]
    if kind == 'var':
        name = node[1]
        if name in shadows:
            return ('num',shadows[name]),set(),False
        return node,set(dependencies.get(name,{name})),name in unresolved
    if kind == 'binary':
        _,op,left,right = node
        def var(value,names): return value[0] == 'var' and value[1] in names
        def day_ratio(value):
            return value[0] == 'binary' and value[1] == '/' and var(value[2],{'actual_days'}) and var(value[3],{'standard_days'})
        def day_base(value):
            return value[0] == 'binary' and value[1] == '/' and var(value[2],bases) and var(value[3],{'standard_days'})
        if op == '*' and left[0] == right[0] == 'var' and (
            left[1] in bases and right[1] in factors or right[1] in bases and left[1] in factors):
            return ('num',amount),set(),False
        if op == '*' and (var(left,bases) and day_ratio(right) or var(right,bases) and day_ratio(left)
            or day_base(left) and var(right,{'actual_days'}) or day_base(right) and var(left,{'actual_days'})):
            return ('num',amount),set(),False
        if op == '/' and var(right,{'standard_days'}) and left[0] == 'binary' and left[1] == '*' and (
            var(left[2],bases) and var(left[3],{'actual_days'}) or var(left[3],bases) and var(left[2],{'actual_days'})):
            return ('num',amount),set(),False
        a,ar,ab = transform(left,amount,bases,factors,shadows,dependencies,unresolved,variables)
        b,br,bb = transform(right,amount,bases,factors,shadows,dependencies,unresolved,variables)
        refs = ar|br
        unsafe = ab or bb or (op in ('*','/','%','^','**') and 'base_salary' in refs
                             and bool({'attendance_factor','actual_days'} & refs))
        return (kind,op,a,b),refs,unsafe
    if kind == 'call':
        _,name,arguments = node
        values,refs,unsafe = [],set(),False
        selected = None
        if name == 'IF':
            from app.services.expr import evaluate
            selected = 1 if evaluate(arguments[0],variables) else 2
        for i,arg in enumerate(arguments):
            if name == 'IF' and i != selected:
                values.append(arg)
                continue
            value,used,bad = transform(arg,amount,bases,factors,shadows,dependencies,unresolved,variables)
            values.append(value);refs |= used;unsafe |= bad
        return (kind,name,values),refs,unsafe
    if kind == 'neg':
        value,refs,unsafe = transform(node[1],amount,bases,factors,shadows,dependencies,unresolved,variables)
        return (kind,value),refs,unsafe
    return node,set(),False


def uses_proportional_income(items):
    """旧草稿仅在实际收入表达了月薪出勤折算时要求重新试算。"""
    from app.services.expr import parse
    def references(node):
        if node[0] == 'var': return {node[1]}
        if node[0] == 'binary': return references(node[2])|references(node[3])
        if node[0] == 'neg': return references(node[1])
        if node[0] == 'call': return set().union(*(references(arg) for arg in node[2]))
        return set()
    trees = {item.code:parse(item.formula) for item in items}
    refs = {code:references(node) for code,node in trees.items()}
    for _ in items:
        refs = {code:used.union(*(refs.get(name,set()) for name in used)) for code,used in refs.items()}
    flagged = set()
    def proportional(node):
        if node[0] == 'var': return node[1] in flagged
        if node[0] == 'binary':
            used = references(node)
            used = used.union(*(refs.get(name,set()) for name in used))
            return (node[1] in ('*','/','%','^','**') and 'base_salary' in used and
                    bool({'attendance_factor','actual_days'} & used)) or proportional(node[2]) or proportional(node[3])
        if node[0] == 'neg': return proportional(node[1])
        if node[0] == 'call': return any(proportional(arg) for arg in (node[2][1:] if node[1] == 'IF' else node[2]))
        return False
    for _ in items:
        flagged.update(code for code,node in trees.items() if proportional(node))
    return any(item.item_type == 'income' and item.code in flagged for item in items)
