import pytest
from django.http import Http404
from django.test import RequestFactory

from commcare_connect.solicitation.models import Solicitation, SolicitationReviewer
from commcare_connect.solicitation.tests.factories import (
    SolicitationFactory,
    SolicitationReviewerFactory,
)
from commcare_connect.solicitation.views import SolicitationReviewMixin
from commcare_connect.users.tests.factories import OrganizationFactory

pytestmark = pytest.mark.django_db

Role = SolicitationReviewer.Role


@pytest.fixture
def solicitation(organization):
    return SolicitationFactory(organization=organization)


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
