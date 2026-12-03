from decimal import Decimal as D

import pytest

from app.services.training_performance import TrainingPeriodTotals, TrainingWeights, performance_score


def weights(training='20'):
    return TrainingWeights(D(training), D('50'), D('30'), D('20'))


def test_two_layers_and_no_premature_rounding():
    result = performance_score(weights(), TrainingPeriodTotals(4, 3, 2, 1, 600, 300), D('80'))
    assert result['training_score'] == D('62.50')
    assert result['training_points'] == D('12.50')
    assert result['overall_score'] == D('76.50')


def test_unassigned_employee_keeps_all_other_points():
    result = performance_score(weights(), TrainingPeriodTotals(0, 0, 0, 0, 0, 0), D('86'))
    assert result['status'] == 'excluded' and result['overall_score'] == D('86')
    assert result['training_score'] is None and result['training_points'] is None


def test_no_exam_redistributes_to_completion_and_hours():
    result = performance_score(weights(), TrainingPeriodTotals(2, 1, 0, 0, 100, 100), D('80'))
    assert result['rates']['exams'] is None
    assert result['training_score'] == D('64.29')
    assert result['overall_score'] == D('76.86')


def test_required_exam_not_taken_counts_zero_and_extra_hours_do_not_add_bonus():
    result = performance_score(weights('100'), TrainingPeriodTotals(2, 2, 1, 0, 60, 90), None)
    assert result['rates']['hours'] == 100 and result['rates']['exams'] == 0
    assert result['overall_score'] == D('70')


def test_wait_for_unentered_other_marks_and_allow_zero():
    totals = TrainingPeriodTotals(1, 1, 1, 1, 60, 60)
    assert performance_score(weights(), totals, None)['overall_score'] is None
    assert performance_score(weights(), totals, D(0))['overall_score'] == D(20)


def test_no_weight_with_available_data_needs_review():
    exam_only = TrainingWeights(D('20'), D(0), D(100), D(0))
    assert performance_score(exam_only, TrainingPeriodTotals(1, 1, 0, 0, 60, 60), D(85))['status'] == 'needs_review'


@pytest.mark.parametrize('values', [('20', '60', '30', '20'), ('101', '50', '30', '20'), ('20', '100', '20', '-20')])
def test_reject_invalid_weight(values):
    with pytest.raises(ValueError):
        TrainingWeights(*map(D, values))
