from datetime import timedelta

import pytest
from django.utils import timezone
from waffle.testutils import override_switch

from commcare_connect.flags.switch_names import SOLICITATIONS
from commcare_connect.organization.models import UserOrganizationMembership
from commcare_connect.solicitation.models import Solicitation, SolicitationApplication
from commcare_connect.solicitation.tasks import build_solicitation_summaries, send_weekly_application_digests
from commcare_connect.solicitation.tests.factories import (
    SolicitationApplicationFactory,
    SolicitationFactory,
)
from commcare_connect.users.tests.factories import OrganizationFactory, ProgramManagerOrgWithUsersFactory

Status = Solicitation.Status
AppStatus = SolicitationApplication.Status

pytestmark = pytest.mark.django_db


@pytest.fixture
def solicitation(program_manager_org):
    return SolicitationFactory(organization=program_manager_org, status=Status.ACTIVE)


@pytest.fixture
def since():
    return timezone.now() - timedelta(weeks=1)


def _application(solicitation, status=AppStatus.UNDER_REVIEW, days_ago=1, name=None):
    """An application submitted `days_ago` days ago; pass None for one never submitted."""
    extra = {"organization__name": name} if name else {}
    submitted_date = timezone.now() - timedelta(days=days_ago) if days_ago is not None else None
    return SolicitationApplicationFactory(
        solicitation=solicitation, status=status, submitted_date=submitted_date, **extra
    )


def test_summary_lists_applications_submitted_since(solicitation, since):
    """Lists the applications submitted since the given date by applicant name, whatever their status now,
    including ones already decided. Older applications, drafts and withdrawn applications are left out."""
    submitted = _application(solicitation, status=AppStatus.SUBMITTED, name="Charlie")
    under_review = _application(solicitation, name="Alpha")
    rejected = _application(solicitation, status=AppStatus.REJECTED, name="Bravo")
    _application(solicitation, days_ago=8)
    _application(solicitation, status=AppStatus.DRAFT, days_ago=None)
    _application(solicitation, status=AppStatus.WITHDRAWN)

    [summary] = build_solicitation_summaries([solicitation.organization], since=since)[solicitation.organization]

    assert summary.solicitation == solicitation
    assert summary.new_applications == [under_review, rejected, submitted]


@pytest.mark.parametrize(
    "status, days_ago",
    [
        (AppStatus.UNDER_REVIEW, 8),  # submitted before the past week
        (AppStatus.DRAFT, None),
        (AppStatus.WITHDRAWN, 1),
    ],
)
def test_summaries_leave_out_solicitations_without_new_applications(solicitation, since, status, days_ago):
    """A solicitation whose only application is not new gets no summary, so its organization is left out."""
    _application(solicitation, status=status, days_ago=days_ago)

    assert build_solicitation_summaries([solicitation.organization], since=since) == {}


def test_summaries_leave_out_other_organizations(solicitation, program_manager_org, since):
    """Only the given organizations' solicitations are summarised; another organization's solicitation with a new
    application is ignored."""
    _application(SolicitationFactory(status=Status.ACTIVE))
    _application(solicitation)

    assert list(build_solicitation_summaries([program_manager_org], since=since)) == [program_manager_org]


def test_sends_digest_to_organization_admins(solicitation, mock_send_mail, solicitations_on):
    """The email goes to the organization's admins, and both the text and HTML versions show the solicitation's
    title and each new applicant's name and status, and nothing about older applications or the deadline."""
    application = _application(solicitation)
    _application(solicitation, days_ago=8, name="Old Applicant")

    send_weekly_application_digests()

    [call] = mock_send_mail.delay.call_args_list
    admin_emails = solicitation.organization.get_member_emails(role=UserOrganizationMembership.Role.ADMIN)
    assert call.kwargs["recipient_list"] == admin_emails
    for body in (call.kwargs["message"], call.kwargs["html_message"]):
        assert solicitation.title in body
        assert application.organization.name in body
        assert "Under Review" in body
        assert "Old Applicant" not in body
        assert "deadline" not in body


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
