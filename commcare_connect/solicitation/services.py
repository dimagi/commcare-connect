from dataclasses import dataclass
from functools import partial

from django.db import transaction
from django.utils.timezone import now

from commcare_connect.solicitation.models import SolicitationApplication, SolicitationApplicationReview
from commcare_connect.solicitation.tasks import send_application_under_review_email
from commcare_connect.solicitation.utils.scoring import weighted_overall_score


@dataclass(frozen=True)
class ReviewInput:
    scores: dict
    recommendation: str
    notes: str
    tags: list[str]
    submit: bool


class ApplicationNotReviewable(Exception):
    pass


class ReviewAlreadySubmitted(Exception):
    pass


@transaction.atomic
def pick_up_application(application, user):
    # Locked, so two reviewers picking it up at once send the applicant one email.
    application = SolicitationApplication.objects.select_for_update().get(pk=application.pk)
    if application.status == SolicitationApplication.Status.UNDER_REVIEW:
        return
    if application.status != SolicitationApplication.Status.SUBMITTED:
        raise ApplicationNotReviewable()
    application.status = SolicitationApplication.Status.UNDER_REVIEW
    application.modified_by = user.email
    application.save(update_fields=["status", "modified_by", "date_modified"])
    transaction.on_commit(partial(send_application_under_review_email, application.pk))


@transaction.atomic
def save_review(application, reviewer, review_input):
    application = SolicitationApplication.objects.select_for_update().get(pk=application.pk)
    if application.status != SolicitationApplication.Status.UNDER_REVIEW:
        raise ApplicationNotReviewable()
    review, _created = SolicitationApplicationReview.objects.select_for_update().get_or_create(
        application=application, reviewer=reviewer, defaults={"created_by": reviewer.email}
    )
    if review.submitted_date:
        raise ReviewAlreadySubmitted()

    _save_criterion_scores(review, review_input.scores, reviewer.email)
    review.recommendation = review_input.recommendation
    review.notes = review_input.notes
    review.tags = review_input.tags
    review.overall_score = weighted_overall_score(review.criterion_scores.select_related("criterion"))
    review.submitted_date = now() if review_input.submit else None
    review.modified_by = reviewer.email
    review.save()
    return review


def _save_criterion_scores(review, scores, user_email):
    unscored = [criterion for criterion, (score, _comment) in scores.items() if score is None]
    review.criterion_scores.filter(criterion__in=unscored).delete()
    for criterion, (score, comment) in scores.items():
        if score is not None:
            defaults = {"score": score, "comment": comment, "modified_by": user_email}
            review.criterion_scores.update_or_create(
                criterion=criterion, defaults=defaults, create_defaults=defaults | {"created_by": user_email}
            )
