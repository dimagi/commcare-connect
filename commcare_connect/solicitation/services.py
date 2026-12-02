from functools import partial

from django.db import transaction

from commcare_connect.solicitation.models import SolicitationApplication
from commcare_connect.solicitation.tasks import send_application_under_review_email


class ApplicationNotReviewable(Exception):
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
