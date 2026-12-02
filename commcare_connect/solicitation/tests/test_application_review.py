import pytest
from django.http import Http404
from django.test import RequestFactory
from django.utils.timezone import now

from commcare_connect.solicitation.models import Solicitation, SolicitationApplication, SolicitationReviewer
from commcare_connect.solicitation.services import (
    ApplicationNotReviewable,
    pick_up_application,
)
from commcare_connect.solicitation.tests.factories import (
    SolicitationApplicationFactory,
    SolicitationFactory,
    SolicitationReviewerFactory,
)
from commcare_connect.solicitation.views import SolicitationReviewMixin
from commcare_connect.users.tests.factories import OrganizationFactory

pytestmark = pytest.mark.django_db

Status = SolicitationApplication.Status
Role = SolicitationReviewer.Role


@pytest.fixture
def solicitation(organization):
    return SolicitationFactory(organization=organization)


@pytest.fixture
def reviewer(solicitation, org_user_member):
    SolicitationReviewerFactory(solicitation=solicitation, user=org_user_member)
    return org_user_member


@pytest.fixture
def application(solicitation):
    return SolicitationApplicationFactory(solicitation=solicitation, status=Status.UNDER_REVIEW, submitted_date=now())


def test_pick_up_moves_a_submitted_application_under_review_and_emails_once(
    application, reviewer, mock_send_mail, django_capture_on_commit_callbacks
):
    SolicitationApplication.objects.filter(pk=application.pk).update(status=Status.SUBMITTED)

    with django_capture_on_commit_callbacks(execute=True):
        pick_up_application(application, reviewer)
        pick_up_application(application, reviewer)

    application.refresh_from_db()
    assert application.status == Status.UNDER_REVIEW
    [email] = mock_send_mail.delay.call_args_list
    assert email.kwargs["recipient_list"] == [application.submitter_email]


@pytest.mark.parametrize("status", [Status.DRAFT, Status.AWARDED, Status.REJECTED, Status.WITHDRAWN])
def test_pick_up_refuses_applications_that_are_not_submitted(application, reviewer, mock_send_mail, status):
    SolicitationApplication.objects.filter(pk=application.pk).update(status=status)

    with pytest.raises(ApplicationNotReviewable):
        pick_up_application(application, reviewer)

    application.refresh_from_db()
    assert application.status == status
    assert not mock_send_mail.delay.called


def _review_gate(user, organization, solicitation):
    view = SolicitationReviewMixin()
    view.request = RequestFactory().get("/")
    view.request.user = user
    view.request.org = organization
    view.kwargs = {"solicitation_id": solicitation.solicitation_id}
    return view


@pytest.mark.parametrize("role, can_score", [(Role.REVIEWER, True), (Role.OBSERVER, False)])
def test_review_gate_lets_the_review_team_in(organization, solicitation, org_user_member, role, can_score):
    SolicitationReviewerFactory(solicitation=solicitation, user=org_user_member, role=role)

    gate = _review_gate(org_user_member, organization, solicitation)

    assert gate.solicitation == solicitation
    assert gate.can_score is can_score


@pytest.mark.parametrize(
    "posted_here, on_team, status",
    [
        (True, False, Solicitation.Status.ACTIVE),
        (False, True, Solicitation.Status.ACTIVE),
        (True, True, Solicitation.Status.CANCELLED),
    ],
    ids=["off the review team", "another organization's", "cancelled"],
)
def test_review_gate_turns_away(organization, org_user_member, posted_here, on_team, status):
    posted_by = organization if posted_here else OrganizationFactory()
    solicitation = SolicitationFactory(organization=posted_by, status=status)
    if on_team:
        SolicitationReviewerFactory(solicitation=solicitation, user=org_user_member)

    with pytest.raises(Http404):
        _review_gate(org_user_member, organization, solicitation).solicitation
