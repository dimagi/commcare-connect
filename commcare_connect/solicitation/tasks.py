import logging

from allauth.utils import build_absolute_uri
from django.db import transaction
from django.db.models.functions import Now
from django.template.loader import render_to_string
from django.urls import reverse

from commcare_connect.solicitation.models import (
    Solicitation,
    SolicitationApplication,
    SolicitationInvitation,
    SolicitationReviewer,
)
from commcare_connect.utils.tasks import send_mail_async
from config import celery_app

logger = logging.getLogger(__name__)


def send_solicitation_invite_emails(invitation_ids):
    """Emails each invited organization's members; one email per organization."""
    invitations = SolicitationInvitation.objects.select_related("solicitation__organization", "organization").filter(
        pk__in=invitation_ids
    )
    for invitation in invitations:
        recipient_emails = invitation.organization.get_member_emails()
        if not recipient_emails:
            continue

        solicitation = invitation.solicitation
        context = {
            "solicitation": solicitation,
            "solicitation_url": build_absolute_uri(
                None, reverse("marketplace:detail", args=[solicitation.solicitation_id])
            ),
        }
        send_mail_async.delay(
            subject=f"Invitation to apply: {invitation.solicitation.title}",
            message=render_to_string("solicitation/email/invitation.txt", context),
            recipient_list=recipient_emails,
            html_message=render_to_string("solicitation/email/invitation.html", context),
        )


def send_reviewer_assignment_emails(assignment_ids):
    """Emails each person just added to a solicitation as a reviewer or observer."""
    assignments = (
        SolicitationReviewer.objects.select_related("solicitation__organization", "user")
        .filter(pk__in=assignment_ids)
        .exclude(user__email__isnull=True)
        .exclude(user__email="")
    )
    for assignment in assignments:
        solicitation = assignment.solicitation
        context = {
            "assignment": assignment,
            "solicitation": solicitation,
            "reviews_url": build_absolute_uri(
                None,
                reverse(
                    "solicitation_reviews:applications",
                    args=[solicitation.organization.slug, solicitation.solicitation_id],
                ),
            ),
        }
        send_mail_async.delay(
            subject=f"{assignment.get_role_display()} assignment: {assignment.solicitation.title}",
            message=render_to_string("solicitation/email/reviewer_assignment.txt", context),
            recipient_list=[assignment.user.email],
            html_message=render_to_string("solicitation/email/reviewer_assignment.html", context),
        )


def send_application_under_review_email(application_id):
    application = SolicitationApplication.objects.select_related("solicitation__organization", "organization").get(
        pk=application_id
    )
    # TODO: link to the applicant's application page once it exists (CCCT-2622).
    context = {"application": application, "solicitation": application.solicitation}
    send_mail_async.delay(
        subject=f"Your application to {application.solicitation.title} is under review",
        message=render_to_string("solicitation/email/application_under_review.txt", context),
        recipient_list=[application.submitter_email],
        html_message=render_to_string("solicitation/email/application_under_review.html", context),
    )


APPLICATION_EMAIL_SUBJECTS = {
    "shortlisted": "Your application to {title} has been shortlisted",
    "unshortlisted": "Update on your application to {title}",
    "rejected": "Update on your application to {title}",
}


def send_application_emails(application_ids, kind):
    applications = SolicitationApplication.objects.select_related("solicitation__organization").filter(
        pk__in=application_ids
    )
    for application in applications:
        context = {"kind": kind, "application": application, "solicitation": application.solicitation}
        send_mail_async.delay(
            subject=APPLICATION_EMAIL_SUBJECTS[kind].format(title=application.solicitation.title),
            message=render_to_string("solicitation/email/application_update.txt", context),
            recipient_list=[application.submitter_email],
            html_message=render_to_string("solicitation/email/application_update.html", context),
        )


@celery_app.task()
def update_solicitation_statuses():
    """Runs hourly to move solicitations to the status their dates imply."""
    # Scheduled ones too: one whose deadline passed before it was taken live closes without going live.
    closed = Solicitation.objects.filter(
        status__in=[Solicitation.Status.ACTIVE, Solicitation.Status.SCHEDULED], application_deadline__lte=Now()
    ).update(status=Solicitation.Status.CLOSED)
    if closed:
        logger.info("Closed %s expired solicitation(s)", closed)
    _take_scheduled_solicitations_live()


def _take_scheduled_solicitations_live():
    """Activates scheduled solicitations whose go-live date has passed and sends the invitation emails held back
    while they were scheduled."""
    with transaction.atomic():
        # Locked so an organization invited meanwhile is either saved first, and emailed here, or finds the
        # solicitation live once this commits and is emailed straight away (see SolicitationInvitationsView).
        live_ids = list(
            Solicitation.objects.filter(status=Solicitation.Status.SCHEDULED, go_live_date__lte=Now())
            .select_for_update()
            .values_list("pk", flat=True)
        )
        held_invitation_ids = list(
            SolicitationInvitation.objects.filter(solicitation__in=live_ids).values_list("pk", flat=True)
        )
        Solicitation.objects.filter(pk__in=live_ids).update(status=Solicitation.Status.ACTIVE)
    if live_ids:
        logger.info("Took %s scheduled solicitation(s) live", len(live_ids))
    send_solicitation_invite_emails(held_invitation_ids)
