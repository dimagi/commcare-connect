from decimal import Decimal

import pytest
from waffle.testutils import override_switch

from commcare_connect.flags.flag_names import SOLICITATION_WEEKLY_DIGEST
from commcare_connect.flags.models import Flag
from commcare_connect.flags.switch_names import SOLICITATIONS
from commcare_connect.organization.models import UserOrganizationMembership
from commcare_connect.solicitation.models import Solicitation, SolicitationApplication
from commcare_connect.solicitation.tasks import build_weekly_digests, send_weekly_application_digests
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


@pytest.fixture
def digest_flag(program_manager_org):
    flag, _ = Flag.objects.get_or_create(name=SOLICITATION_WEEKLY_DIGEST)
    flag.organizations.add(program_manager_org)
    return flag


def _application(solicitation, status=AppStatus.UNDER_REVIEW, scores=()):
    application = SolicitationApplicationFactory(solicitation=solicitation, status=status)
    for score in scores:
        SolicitationApplicationReviewFactory(application=application, overall_score=score, submitted=True)
    return application


def test_digest_counts_applications_and_lists_scores(solicitation):
    _application(solicitation, status=AppStatus.DRAFT)
    _application(solicitation, status=AppStatus.SUBMITTED)
    _application(solicitation, status=AppStatus.UNDER_REVIEW)
    _application(solicitation, status=AppStatus.WITHDRAWN)
    # A review still in draft is not a score, so its application is still awaiting review.
    draft_reviewed = _application(solicitation)
    SolicitationApplicationReviewFactory(application=draft_reviewed, overall_score=90)
    low = _application(solicitation, scores=[40])
    high = _application(solicitation, scores=[80, 90])
    rejected = _application(solicitation, status=AppStatus.REJECTED, scores=[20])

    [digest] = build_weekly_digests([solicitation.organization])[solicitation.organization]

    assert digest.solicitation == solicitation
    assert digest.awaiting_review_count == 3
    assert digest.draft_count == 1
    assert [(application, application.average_score) for application in digest.scored_applications] == [
        (high, Decimal("85")),
        (low, Decimal("40")),
        (rejected, Decimal("20")),
    ]


def test_partly_reviewed_application_is_awaiting_review_and_scored(solicitation):
    reviewer, _other_reviewer = SolicitationReviewerFactory.create_batch(2, solicitation=solicitation)
    application = _application(solicitation)
    SolicitationApplicationReviewFactory(
        application=application, reviewer=reviewer.user, overall_score=70, submitted=True
    )

    [digest] = build_weekly_digests([solicitation.organization])[solicitation.organization]

    assert digest.awaiting_review_count == 1
    assert digest.scored_applications == [application]


def test_closed_solicitation_leaves_out_drafts(program_manager_org):
    solicitation = SolicitationFactory(organization=program_manager_org, status=Status.CLOSED)
    _application(solicitation)
    _application(solicitation, status=AppStatus.DRAFT)

    [digest] = build_weekly_digests([program_manager_org])[program_manager_org]

    assert (digest.awaiting_review_count, digest.draft_count) == (1, 0)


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
def test_digest_includes_solicitations_with_work_left(program_manager_org, status, application_status, included):
    solicitation = SolicitationFactory(organization=program_manager_org, status=status)
    if application_status:
        _application(solicitation, status=application_status)

    digests = build_weekly_digests([program_manager_org])

    assert [digest.solicitation for digest in digests.get(program_manager_org, [])] == (
        [solicitation] if included else []
    )


def test_digest_leaves_out_other_organizations(solicitation, program_manager_org):
    _application(SolicitationFactory(status=Status.ACTIVE))
    _application(solicitation)

    assert list(build_weekly_digests([program_manager_org])) == [program_manager_org]


def test_sends_digest_to_organization_admins(digest_flag, solicitation, mock_send_mail, solicitations_on):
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


def test_one_failed_digest_does_not_stop_the_others(digest_flag, solicitation, mock_send_mail, solicitations_on):
    other = SolicitationFactory(organization=ProgramManagerOrgWithUsersFactory(), status=Status.ACTIVE)
    digest_flag.organizations.add(other.organization)
    _application(solicitation)
    _application(other)
    mock_send_mail.delay.side_effect = [Exception("mail server down"), None]

    send_weekly_application_digests()

    assert mock_send_mail.delay.call_count == 2


def test_no_digest_for_organization_no_longer_program_manager(
    digest_flag, solicitation, mock_send_mail, solicitations_on
):
    _application(solicitation)
    solicitation.organization.program_manager = False
    solicitation.organization.save()

    send_weekly_application_digests()

    mock_send_mail.delay.assert_not_called()


def test_no_digest_for_organization_not_on_flag(digest_flag, mock_send_mail, solicitations_on):
    _application(SolicitationFactory(status=Status.ACTIVE))

    send_weekly_application_digests()

    mock_send_mail.delay.assert_not_called()


def test_no_digest_for_organization_without_admins(digest_flag, mock_send_mail, solicitations_on):
    organization = OrganizationFactory(program_manager=True)
    digest_flag.organizations.add(organization)
    _application(SolicitationFactory(organization=organization, status=Status.ACTIVE))

    send_weekly_application_digests()

    mock_send_mail.delay.assert_not_called()


def test_no_digest_without_flag(solicitation, mock_send_mail, solicitations_on):
    _application(solicitation)

    send_weekly_application_digests()

    mock_send_mail.delay.assert_not_called()


def test_no_digest_while_solicitations_switched_off(digest_flag, solicitation, mock_send_mail):
    _application(solicitation)

    with override_switch(SOLICITATIONS, active=False):
        send_weekly_application_digests()

    mock_send_mail.delay.assert_not_called()
