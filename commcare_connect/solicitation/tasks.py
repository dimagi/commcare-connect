import logging
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

from allauth.utils import build_absolute_uri
from django.db import transaction
from django.db.models import Exists, F, OuterRef, Prefetch, Q
from django.db.models.functions import Now
from django.template.loader import render_to_string
from django.urls import reverse
from waffle import switch_is_active

from commcare_connect.flags.switch_names import SOLICITATIONS
from commcare_connect.organization.models import Organization, UserOrganizationMembership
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
                None, reverse("solicitation_reviews:list", args=[solicitation.organization.slug])
            ),
        }
        send_mail_async.delay(
            subject=f"{assignment.get_role_display()} assignment: {assignment.solicitation.title}",
            message=render_to_string("solicitation/email/reviewer_assignment.txt", context),
            recipient_list=[assignment.user.email],
            html_message=render_to_string("solicitation/email/reviewer_assignment.html", context),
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


@celery_app.task()
def send_weekly_application_digests() -> None:
    """Runs weekly to email the admins of each program manager organization a summary of the applications to its
    solicitations."""
    if not switch_is_active(SOLICITATIONS):
        logger.info("The solicitations switch is off; no weekly digests to send.")
        return

    # The digest links to pages only program manager organizations can open.
    organizations = Organization.objects.filter(program_manager=True)
    for organization, summaries in build_solicitation_summaries(organizations).items():
        try:
            _send_weekly_digest_email(organization, summaries)
        except Exception:
            logger.exception("Failed to send the weekly solicitation digest for organization %s", organization.pk)


@dataclass
class SolicitationSummary:
    """One solicitation's section of an organization's weekly digest email."""

    solicitation: Solicitation
    awaiting_review_count: int
    draft_count: int
    # Highest average score first.
    scored_applications: list[SolicitationApplication]
    applications_url: str


def build_solicitation_summaries(
    organizations: Iterable[Organization],
) -> dict[Organization, list[SolicitationSummary]]:
    """Returns a summary of each organization's solicitations, grouped by organization, for its weekly digest email.

    Covers open solicitations with applications, and closed ones with applications still to decide on. Organizations
    with nothing to report are left out."""
    undecided = SolicitationApplication.objects.filter(
        solicitation=OuterRef("pk"), status__in=SolicitationApplication.UNDECIDED_STATUSES
    )
    applications = (
        SolicitationApplication.objects.exclude(status=SolicitationApplication.Status.WITHDRAWN)
        .with_review_summary()
        .select_related("organization")
        .order_by(F("average_score").desc(nulls_last=True), "pk")
    )
    solicitations = (
        Solicitation.objects.filter(organization__in=organizations)
        .filter(Q(status=Solicitation.Status.ACTIVE) | Q(Exists(undecided), status=Solicitation.Status.CLOSED))
        .select_related("organization")
        .prefetch_related(Prefetch("applications", queryset=applications, to_attr="listed_applications"))
        .order_by("application_deadline", "pk")
    )

    summaries = defaultdict(list)
    for solicitation in solicitations:
        summary = _summarise_solicitation(solicitation, solicitation.listed_applications)
        if summary.awaiting_review_count or summary.draft_count or summary.scored_applications:
            summaries[solicitation.organization].append(summary)
    return dict(summaries)


def _summarise_solicitation(
    solicitation: Solicitation, applications: list[SolicitationApplication]
) -> SolicitationSummary:
    return SolicitationSummary(
        solicitation=solicitation,
        # Undecided and not scored yet, or scored by only some of the solicitation's reviewers.
        awaiting_review_count=sum(
            application.status in SolicitationApplication.UNDECIDED_STATUSES
            and (application.average_score is None or application.reviewed_count < application.reviewer_count)
            for application in applications
        ),
        # Drafts on a closed solicitation can no longer be submitted.
        draft_count=sum(application.status == SolicitationApplication.Status.DRAFT for application in applications)
        if solicitation.is_open
        else 0,
        # TODO: leave scores out for reviewers who haven't submitted yet once hide_scores_until_submit is enforced;
        # the received applications page doesn't enforce it either.
        scored_applications=[application for application in applications if application.average_score is not None],
        applications_url=build_absolute_uri(
            None,
            reverse(
                "received_applications:list",
                args=[solicitation.organization.slug],
                query={"solicitation": solicitation.solicitation_id},
            ),
        ),
    )


def _send_weekly_digest_email(organization: Organization, summaries: list[SolicitationSummary]) -> None:
    recipient_emails = organization.get_member_emails(role=UserOrganizationMembership.Role.ADMIN)
    if not recipient_emails:
        return

    context = {"organization": organization, "summaries": summaries}
    send_mail_async.delay(
        subject=f"Weekly summary of applications to {organization.name}'s solicitations",
        message=render_to_string("solicitation/email/weekly_digest.txt", context),
        recipient_list=recipient_emails,
        html_message=render_to_string("solicitation/email/weekly_digest.html", context),
    )
