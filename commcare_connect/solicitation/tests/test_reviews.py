import pytest
from django.utils.timezone import now

from commcare_connect.solicitation.models import Solicitation, SolicitationReviewer
from commcare_connect.solicitation.tests.factories import SolicitationFactory, SolicitationReviewerFactory

pytestmark = pytest.mark.django_db

Role = SolicitationReviewer.Role


def assign(user, role=Role.REVIEWER, **solicitation_kwargs):
    solicitation = SolicitationFactory(**solicitation_kwargs)
    SolicitationReviewerFactory(solicitation=solicitation, user=user, role=role)
    return solicitation


@pytest.mark.parametrize("status", Solicitation.Status)
def test_reviewed_by_skips_cancelled_solicitations(org_user_member, organization, status):
    solicitation = assign(org_user_member, organization=organization, status=status, go_live_date=now())

    reviewed = Solicitation.objects.reviewed_by(org_user_member).filter(pk=solicitation.pk).exists()

    assert reviewed is (status != Solicitation.Status.CANCELLED)


def test_reviewed_by_gives_the_users_own_role(org_user_member, org_user_admin, organization):
    solicitation = assign(org_user_member, role=Role.OBSERVER, organization=organization)
    SolicitationReviewerFactory(solicitation=solicitation, user=org_user_admin, role=Role.REVIEWER)

    assert [s.review_role for s in Solicitation.objects.reviewed_by(org_user_member)] == [Role.OBSERVER]
