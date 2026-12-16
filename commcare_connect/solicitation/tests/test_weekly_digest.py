from decimal import Decimal

import pytest
from waffle.testutils import override_switch

from commcare_connect.flags.switch_names import SOLICITATIONS
from commcare_connect.organization.models import UserOrganizationMembership
from commcare_connect.solicitation.models import Solicitation, SolicitationApplication
from commcare_connect.solicitation.tasks import build_solicitation_summaries, send_weekly_application_digests
from commcare_connect.solicitation.tests.factories import (
    SolicitationApplicationFactory,
    SolicitationApplicationReviewFactory,
    SolicitationFactory,
    SolicitationReviewerFactory,
)
from commcare_connect.users.tests.factories import OrganizationFactory, ProgramManagerOrgWithUsersFactory

Status = Solicitation.Status
AppStatus = SolicitationApplication.Status

pytestmark = pytest.mark.django_db


@pytest.fixture
def solicitation(program_manager_org):
    return SolicitationFactory(organization=program_manager_org, status=Status.ACTIVE)


def _application(solicitation, status=AppStatus.UNDER_REVIEW, scores=()):
    application = SolicitationApplicationFactory(solicitation=solicitation, status=status)
    for score in scores:
        SolicitationApplicationReviewFactory(application=application, overall_score=score, submitted=True)
    return application


def test_summary_counts_applications_and_lists_scores(solicitation):
    """Counts the applications on an open solicitation by status and lists the scored ones.

    Pending review: the submitted one, the unscored one under review, and the one with only a draft review (3).
    Scored applications with no reviews outstanding are not pending. Drafts: 1. The withdrawn application is not
    counted anywhere. Scored applications are listed highest average first and include decided ones, such as the
    rejected application."""
    _application(solicitation, status=AppStatus.DRAFT)
    _application(solicitation, status=AppStatus.SUBMITTED)
    _application(solicitation, status=AppStatus.UNDER_REVIEW)
    _application(solicitation, status=AppStatus.WITHDRAWN)
    # A review still in draft is not a score, so its application is still pending review.
    draft_reviewed = _application(solicitation)
    SolicitationApplicationReviewFactory(application=draft_reviewed, overall_score=90)
    low = _application(solicitation, scores=[40])
    high = _application(solicitation, scores=[80, 90])
    rejected = _application(solicitation, status=AppStatus.REJECTED, scores=[20])

    [summary] = build_solicitation_summaries([solicitation.organization])[solicitation.organization]

    assert summary.solicitation == solicitation
    assert summary.pending_review_count == 3
    assert summary.draft_count == 1
    assert [(application, application.average_score) for application in summary.scored_applications] == [
        (high, Decimal("85")),
        (low, Decimal("40")),
        (rejected, Decimal("20")),
    ]


def test_partly_reviewed_application_is_pending_review_and_scored(solicitation):
    """An application reviewed by one of its two reviewers is both counted as pending review and listed with its
    score."""
    reviewer, _other_reviewer = SolicitationReviewerFactory.create_batch(2, solicitation=solicitation)
    application = _application(solicitation)
    SolicitationApplicationReviewFactory(
        application=application, reviewer=reviewer.user, overall_score=70, submitted=True
    )

    [summary] = build_solicitation_summaries([solicitation.organization])[solicitation.organization]

    assert summary.pending_review_count == 1
    assert summary.scored_applications == [application]


def test_closed_solicitation_leaves_out_drafts(program_manager_org):
    """A closed solicitation still gets a summary while it has an application to decide on, but its drafts are not
    counted, because they can no longer be submitted."""
    solicitation = SolicitationFactory(organization=program_manager_org, status=Status.CLOSED)
    _application(solicitation)
    _application(solicitation, status=AppStatus.DRAFT)

    [summary] = build_solicitation_summaries([program_manager_org])[program_manager_org]

    assert (summary.pending_review_count, summary.draft_count) == (1, 0)


@pytest.mark.parametrize(
    "status, application_status, included",
    [
        (Status.ACTIVE, AppStatus.UNDER_REVIEW, True),
        (Status.ACTIVE, AppStatus.DRAFT, True),
        (Status.ACTIVE, None, False),  # nothing to report
        (Status.CLOSED, AppStatus.UNDER_REVIEW, True),  # still being reviewed after its deadline
        (Status.CLOSED, AppStatus.REJECTED, False),  # every application decided
        (Status.CLOSED, AppStatus.DRAFT, False),  # drafts can no longer be submitted
        (Status.CANCELLED, AppStatus.UNDER_REVIEW, False),
    ],
)
def test_summaries_include_solicitations_with_work_left(program_manager_org, status, application_status, included):
    """Which solicitations get a summary, by solicitation status and the status of its one application."""
    solicitation = SolicitationFactory(organization=program_manager_org, status=status)
    if application_status:
        _application(solicitation, status=application_status)

    summaries = build_solicitation_summaries([program_manager_org])

    assert [summary.solicitation for summary in summaries.get(program_manager_org, [])] == (
        [solicitation] if included else []
    )


def test_summaries_leave_out_other_organizations(solicitation, program_manager_org):
    """Only the given organizations' solicitations are summarised; another organization's solicitation with an
    application is ignored."""
    _application(SolicitationFactory(status=Status.ACTIVE))
    _application(solicitation)

    assert list(build_solicitation_summaries([program_manager_org])) == [program_manager_org]


def test_sends_digest_to_organization_admins(solicitation, mock_send_mail, solicitations_on):
    """The email goes to the organization's admins, and both the text and HTML versions show the solicitation's
    title, the average score rounded to a whole number out of 100, and "No reviewers" when none are assigned."""
    _application(solicitation, scores=[84.6])

    send_weekly_application_digests()

    [call] = mock_send_mail.delay.call_args_list
    admin_emails = solicitation.organization.get_member_emails(role=UserOrganizationMembership.Role.ADMIN)
    assert call.kwargs["recipient_list"] == admin_emails
    for body in (call.kwargs["message"], call.kwargs["html_message"]):
        assert solicitation.title in body
        # Rounded and labelled the way the received applications page shows them.
        assert "85/100" in body
        assert "No reviewers" in body


def test_sends_one_digest_per_organization_listing_each_solicitation(
    solicitation, program_manager_org, mock_send_mail, solicitations_on
):
    """An organization with two solicitations gets one email that lists both, not one email per solicitation."""
    other = SolicitationFactory(organization=program_manager_org, status=Status.ACTIVE)
    _application(solicitation)
    _application(other)

    send_weekly_application_digests()

    [call] = mock_send_mail.delay.call_args_list
    for body in (call.kwargs["message"], call.kwargs["html_message"]):
        assert solicitation.title in body
        assert other.title in body


def test_digest_leaves_out_zero_pending_review_count(solicitation, mock_send_mail, solicitations_on):
    """A solicitation with only a draft shows the draft line and no "pending review" line."""
    _application(solicitation, status=AppStatus.DRAFT)

    send_weekly_application_digests()

    [call] = mock_send_mail.delay.call_args_list
    for body in (call.kwargs["message"], call.kwargs["html_message"]):
        assert "1 draft application not yet submitted" in body
        assert "pending review" not in body


def test_one_failed_digest_does_not_stop_the_others(solicitation, mock_send_mail, solicitations_on):
    """When sending one organization's email raises an error, the next organization's email is still sent."""
    other = SolicitationFactory(organization=ProgramManagerOrgWithUsersFactory(), status=Status.ACTIVE)
    _application(solicitation)
    _application(other)
    mock_send_mail.delay.side_effect = [Exception("mail server down"), None]

    send_weekly_application_digests()

    assert mock_send_mail.delay.call_count == 2


def test_no_digest_for_organization_no_longer_program_manager(solicitation, mock_send_mail, solicitations_on):
    """No email is sent to an organization that has solicitations but is no longer a program manager."""
    _application(solicitation)
    solicitation.organization.program_manager = False
    solicitation.organization.save()

    send_weekly_application_digests()

    mock_send_mail.delay.assert_not_called()


def test_no_digest_for_organization_without_solicitations(program_manager_org, mock_send_mail, solicitations_on):
    """No email is sent to a program manager organization that has no solicitations."""
    send_weekly_application_digests()

    mock_send_mail.delay.assert_not_called()


def test_no_digest_for_organization_without_admins(mock_send_mail, solicitations_on):
    """No email is sent when the organization has applications to report but no admins to send it to."""
    organization = OrganizationFactory(program_manager=True)
    _application(SolicitationFactory(organization=organization, status=Status.ACTIVE))

    send_weekly_application_digests()

    mock_send_mail.delay.assert_not_called()


def test_no_digest_while_solicitations_switched_off(solicitation, mock_send_mail):
    """No email is sent while the SOLICITATIONS switch is off, even when there are applications to report."""
    _application(solicitation)

    with override_switch(SOLICITATIONS, active=False):
        send_weekly_application_digests()

    mock_send_mail.delay.assert_not_called()
