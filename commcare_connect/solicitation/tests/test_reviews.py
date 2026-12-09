import pytest
from django.urls import reverse
from django.utils.timezone import now

from commcare_connect.solicitation.models import Solicitation, SolicitationReviewer
from commcare_connect.solicitation.templatetags.solicitation_extras import has_reviews_in
from commcare_connect.solicitation.tests.factories import SolicitationFactory, SolicitationReviewerFactory
from commcare_connect.users.tests.factories import MembershipFactory, OrganizationFactory

pytestmark = pytest.mark.django_db

Role = SolicitationReviewer.Role


def my_reviews_url(organization):
    return reverse("solicitation_reviews:list", args=[organization.slug])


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


@pytest.mark.usefixtures("solicitations_on")
def test_my_reviews_lists_the_current_organizations_solicitations(client, org_user_member, organization):
    other_organization = OrganizationFactory()
    MembershipFactory(user=org_user_member, organization=other_organization)
    here = assign(org_user_member, organization=organization)
    elsewhere = assign(org_user_member, organization=other_organization)
    client.force_login(org_user_member)

    for org, expected in [(organization, here), (other_organization, elsewhere)]:
        response = client.get(my_reviews_url(org))
        assert [row.record for row in response.context["table"].rows] == [expected]


@pytest.mark.usefixtures("solicitations_on")
def test_my_reviews_sends_logged_out_visitors_to_log_in(client, organization):
    response = client.get(my_reviews_url(organization))

    assert response.status_code == 302
    assert response.url.startswith(reverse("account_login"))


@pytest.mark.usefixtures("solicitations_on")
def test_my_reviews_is_not_found_for_non_members(client, user, organization):
    assign(user, organization=organization)
    client.force_login(user)

    assert client.get(my_reviews_url(organization)).status_code == 404


def test_has_reviews_in(org_user_member, org_user_admin, organization):
    assign(org_user_member, organization=organization)

    assert has_reviews_in(org_user_member, organization)
    assert not has_reviews_in(org_user_admin, organization)
    assert not has_reviews_in(org_user_member, None)
