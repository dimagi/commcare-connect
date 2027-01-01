import pytest
from django.urls import reverse

from commcare_connect.data_export.tests.helpers import add_export_credentials
from commcare_connect.opportunity.tests.factories import OpportunityFactory
from commcare_connect.users.tests.factories import MembershipFactory, OrgWithUsersFactory


@pytest.mark.django_db
class TestProgramOpportunityOrganizationDataView:
    def test_includes_is_test(self, api_client, organization, org_user_member):
        live_opp = OpportunityFactory(organization=organization, is_test=False)
        test_opp = OpportunityFactory(organization=organization, is_test=True)
        add_export_credentials(api_client, org_user_member)
        url = reverse("data_export:opp_org_program_list")
        response = api_client.get(url)
        assert response.status_code == 200
        is_test_by_id = {opp["id"]: opp["is_test"] for opp in response.json()["opportunities"]}
        assert is_test_by_id[live_opp.id] is False
        assert is_test_by_id[test_opp.id] is True

    @pytest.mark.parametrize("role", ["admin", "member", "viewer"])
    def test_organizations_include_the_callers_role(self, api_client, user, role):
        organization = OrgWithUsersFactory()
        MembershipFactory(user=user, organization=organization, role=role)
        viewer_organization = OrgWithUsersFactory()
        MembershipFactory(user=user, organization=viewer_organization, role="viewer")
        add_export_credentials(api_client, user)

        response = api_client.get(reverse("data_export:opp_org_program_list"))

        assert response.status_code == 200
        roles = [(org["id"], org["role"]) for org in response.json()["organizations"]]
        assert sorted(roles) == sorted([(organization.id, role), (viewer_organization.id, "viewer")])

    def test_includes_learn_less_opportunities(self, api_client, organization, org_user_member):
        learn_less_opp = OpportunityFactory(organization=organization, learn_app=None)
        add_export_credentials(api_client, org_user_member)
        response = api_client.get(reverse("data_export:opp_org_program_list"))
        assert response.status_code == 200
        assert learn_less_opp.id in {opp["id"] for opp in response.json()["opportunities"]}
