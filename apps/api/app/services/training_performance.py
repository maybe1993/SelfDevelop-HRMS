"""按考核期计算培训分及其计入总绩效的分数。"""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP


HUNDRED = Decimal('100')


@dataclass(frozen=True)
class TrainingWeights:
    training: Decimal
    completion: Decimal
    exams: Decimal
    hours: Decimal

    def __post_init__(self):
        values = (self.training, self.completion, self.exams, self.hours)
        if any(not value.is_finite() or not 0 <= value <= 100 for value in values):
            raise ValueError('每项占比都须在 0% 到 100% 之间。')
        if self.completion + self.exams + self.hours != HUNDRED:
            raise ValueError('培训完成率、考试通过率和学习时长达成率的占比合计须为 100%。')


@dataclass(frozen=True)
class TrainingPeriodTotals:
    assigned: int
    completed: int
    exam_required: int
    exam_passed: int
    target_minutes: int
    credited_minutes: int

    def __post_init__(self):
        counts = (self.assigned, self.completed, self.exam_required, self.exam_passed,
                  self.target_minutes, self.credited_minutes)
        if any(type(value) is not int or value < 0 for value in counts):
            raise ValueError('培训记录中的人数、任务数和分钟数必须是非负整数。')
        if self.completed > self.assigned or self.exam_required > self.assigned or self.exam_passed > self.exam_required:
            raise ValueError('培训任务、完成和通过考试的记录不一致，请先核对。')
        if self.assigned == 0 and (self.target_minutes or self.credited_minutes):
            raise ValueError('学习记录未关联本期培训任务，请先核对。')


def percentage(numerator, denominator):
    if not denominator:
        return None
    return min(HUNDRED, Decimal(numerator) * HUNDRED / denominator)


def reported(score):
    return score.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP) if score is not None else None


def performance_score(weights, totals, other_score):
    if other_score is not None and (not other_score.is_finite() or not 0 <= other_score <= 100):
        raise ValueError('其他绩效的分数须在 0 到 100 分之间。')
    rates = {
        'completion': percentage(totals.completed, totals.assigned),
        'exams': percentage(totals.exam_passed, totals.exam_required),
        'hours': percentage(totals.credited_minutes, totals.target_minutes),
    }
    result = dict(rates={name: reported(value) for name, value in rates.items()},
                  training_score=None, training_points=None, overall_score=None)
    if totals.assigned == 0 or weights.training == 0:
        return {**result, 'status': 'excluded' if totals.assigned == 0 else 'zero_weight',
                'overall_score': reported(other_score)}
    weighted = [(value, getattr(weights, name)) for name, value in rates.items()
                if value is not None and getattr(weights, name) > 0]
    total_weight = sum(weight for _, weight in weighted)
    if not total_weight:
        return {**result, 'status': 'needs_review'}
    training = sum(rate * weight for rate, weight in weighted) / total_weight
    points = training * weights.training / HUNDRED
    result.update(training_score=reported(training), training_points=reported(points))
    if weights.training < HUNDRED and other_score is None:
        return {**result, 'status': 'awaiting_other_score'}
    overall = points + (other_score or Decimal(0)) * (HUNDRED - weights.training) / HUNDRED
    return {**result, 'status': 'ready', 'overall_score': reported(overall)}
