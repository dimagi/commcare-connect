from decimal import Decimal

import pytest

from commcare_connect.solicitation.models import SolicitationCriterionScore, SolicitationEvaluationCriterion
from commcare_connect.solicitation.utils.scoring import weighted_overall_score


def scores(*weights_and_scores):
    return [
        SolicitationCriterionScore(score=score, criterion=SolicitationEvaluationCriterion(weight=Decimal(weight)))
        for weight, score in weights_and_scores
    ]


@pytest.mark.parametrize(
    "criterion_scores, expected",
    [
        # The spec's example (Decision 3): contributions of 20 + 15 + 18 + 21.
        (scores((25, 8), (25, 6), (20, 9), (30, 7)), Decimal("74.00")),
        (scores((50, 10), (50, 10)), Decimal("100.00")),
        (scores((50, 1), (50, 1)), Decimal("10.00")),
        # A draft that has scored half its criteria: the unscored half doesn't pull the score down.
        (scores((25, 8), (25, 6)), Decimal("70.00")),
        # 766.67 / 10 rounds half up to two decimal places.
        (scores(("33.33", 7), ("33.33", 8), ("33.34", 8)), Decimal("76.67")),
        (scores(), None),
    ],
)
def test_weighted_overall_score(criterion_scores, expected):
    assert weighted_overall_score(criterion_scores) == expected


def test_weighted_overall_score_accepts_integer_weights():
    criterion_scores = [
        SolicitationCriterionScore(score=7, criterion=SolicitationEvaluationCriterion(weight=weight))
        for weight in (60, 40)
    ]

    assert weighted_overall_score(criterion_scores) == Decimal("70.00")
