from collections.abc import Iterable
from decimal import ROUND_HALF_UP, Decimal

from commcare_connect.solicitation.models import SolicitationCriterionScore


def weighted_overall_score(criterion_scores: Iterable[SolicitationCriterionScore]) -> Decimal:
    """A review's overall score out of 100: the sum of each criterion's score / 10 × weight.

    Unscored criteria count as 0, so a draft's score grows as its criteria are scored. Reads each score's
    criterion, so pass scores fetched with select_related("criterion").
    """
    weighted_sum = sum(score.score * score.criterion.weight for score in criterion_scores)
    return (Decimal(weighted_sum) / 10).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
