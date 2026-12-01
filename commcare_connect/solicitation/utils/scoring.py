from collections.abc import Iterable
from decimal import ROUND_HALF_UP, Decimal

from commcare_connect.solicitation.models import SolicitationCriterionScore


def weighted_overall_score(criterion_scores: Iterable[SolicitationCriterionScore]) -> Decimal | None:
    """A review's overall score out of 100: its criterion scores (out of 10) averaged by criterion weight.

    Only the criteria scored so far count, so a draft review shows a fair running score instead of one dragged
    down by the criteria it hasn't scored yet. Once every criterion is scored the weights total 100, and this is
    the spec's sum of score / 10 × weight. None when nothing is scored. Reads each score's criterion, so pass
    scores fetched with select_related("criterion").
    """
    criterion_scores = list(criterion_scores)
    total_weight = sum(score.criterion.weight for score in criterion_scores)
    if not total_weight:
        return None
    weighted_sum = sum(score.score * score.criterion.weight for score in criterion_scores)
    return (Decimal(weighted_sum) * 10 / total_weight).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
