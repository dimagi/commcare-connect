import pytest

from commcare_connect.data_export.tests.helpers import add_export_credentials, add_export_only_credentials
from commcare_connect.opportunity.tests.factories import OpportunityAccessFactory
from commcare_connect.organization.models import UserOrganizationMembership
from commcare_connect.users.tests.factories import OrganizationFactory, UserFactory
from commcare_connect.utils.test_utils import grant_all_org_access


@pytest.mark.django_db
class TestWorkerSuspension:
    @staticmethod
    def _url(opportunity, action):
        return f"/api/opportunities/{opportunity.opportunity_id}/workers/{action}/"

    @staticmethod
    def _post(api_client, opportunity, action, payload):
        return api_client.post(TestWorkerSuspension._url(opportunity, action), payload, format="json")

    @pytest.mark.parametrize(
        "action, payload_extra, ends_suspended",
        [("suspend", {"reason": "fraud"}, True), ("unsuspend", {}, False)],
    )
    def test_changes_workers_and_returns_usernames(
        self, api_client, active_opportunity, program_manager_org_user_admin, action, payload_extra, ends_suspended
    ):
        accesses = OpportunityAccessFactory.create_batch(
            2, opportunity=active_opportunity, suspended=not ends_suspended, suspension_reason="old"
        )
        api_client.force_authenticate(program_manager_org_user_admin)
        usernames = [a.user.username for a in accesses]
        response = self._post(api_client, active_opportunity, action, {"usernames": usernames, **payload_extra})
        assert response.status_code == 200
        assert response.data == usernames
        for access in accesses:
            access.refresh_from_db()
            assert access.suspended is ends_suspended
            assert access.suspension_reason == payload_extra.get("reason", "old")

    def test_oauth_token_needs_write_scope(self, api_client, active_opportunity, program_manager_org_user_admin):
        access = OpportunityAccessFactory(opportunity=active_opportunity)
        payload = {"usernames": [access.user.username], "reason": "fraud"}
        add_export_only_credentials(api_client, program_manager_org_user_admin)
        response = self._post(api_client, active_opportunity, "suspend", payload)
        assert response.status_code == 403
        access.refresh_from_db()
        assert access.suspended is False

        add_export_credentials(api_client, program_manager_org_user_admin)
        response = self._post(api_client, active_opportunity, "suspend", payload)
        assert response.status_code == 200
        access.refresh_from_db()
        assert access.suspended is True

    def test_unknown_username_changes_nothing(self, api_client, active_opportunity, program_manager_org_user_admin):
        worker = OpportunityAccessFactory(opportunity=active_opportunity)
        other = OpportunityAccessFactory()
        api_client.force_authenticate(program_manager_org_user_admin)
        response = self._post(
            api_client,
            active_opportunity,
            "suspend",
            {"usernames": [worker.user.username, "nobody", other.user.username]},
        )
        assert response.status_code == 400
        assert response.data["usernames"] == ["nobody", other.user.username]
        worker.refresh_from_db()
        assert worker.suspended is False

    def test_duplicate_usernames(self, api_client, active_opportunity, program_manager_org_user_admin):
        access = OpportunityAccessFactory(opportunity=active_opportunity)
        api_client.force_authenticate(program_manager_org_user_admin)
        username = access.user.username
        response = self._post(api_client, active_opportunity, "suspend", {"usernames": [username, username]})
        assert response.status_code == 200
        assert response.data == [username]

    def test_already_suspended_keeps_reason(self, api_client, active_opportunity, program_manager_org_user_admin):
        access = OpportunityAccessFactory(opportunity=active_opportunity, suspended=True, suspension_reason="old")
        api_client.force_authenticate(program_manager_org_user_admin)
        response = self._post(
            api_client, active_opportunity, "suspend", {"usernames": [access.user.username], "reason": "new"}
        )
        assert response.status_code == 200
        assert response.data == [access.user.username]
        access.refresh_from_db()
        assert access.suspension_reason == "old"

    @pytest.mark.parametrize("payload_kind", ["empty", "too_many", "long_reason"])
    def test_invalid_payload(self, api_client, active_opportunity, program_manager_org_user_admin, payload_kind):
        access = OpportunityAccessFactory(opportunity=active_opportunity)
        api_client.force_authenticate(program_manager_org_user_admin)
        payload = {
            "empty": {"usernames": []},
            "too_many": {"usernames": [f"user{i}" for i in range(101)]},
            "long_reason": {"usernames": [access.user.username], "reason": "x" * 301},
        }[payload_kind]
        response = self._post(api_client, active_opportunity, "suspend", payload)
        assert response.status_code == 400
        access.refresh_from_db()
        assert access.suspended is False

    @pytest.mark.parametrize("action", ["suspend", "unsuspend"])
    @pytest.mark.parametrize("caller", ["org_admin", "unrelated_org_admin", "pm_org_member"])
    def test_non_pm_gets_404(
        self, api_client, active_opportunity, org_user_admin, program_manager_org_user_member, action, caller
    ):
        if caller == "org_admin":
            user = org_user_admin
        elif caller == "pm_org_member":
            user = program_manager_org_user_member
        else:
            user = UserFactory()
            UserOrganizationMembership.objects.create(
                user=user, organization=OrganizationFactory(), role=UserOrganizationMembership.Role.ADMIN
            )
        access = OpportunityAccessFactory(opportunity=active_opportunity, suspended=action == "unsuspend")
        api_client.force_authenticate(user)
        response = self._post(api_client, active_opportunity, action, {"usernames": [access.user.username]})
        assert response.status_code == 404
        access.refresh_from_db()
        assert access.suspended is (action == "unsuspend")

    def test_all_org_access_user_can_suspend(self, api_client, active_opportunity):
        access = OpportunityAccessFactory(opportunity=active_opportunity)
        api_client.force_authenticate(grant_all_org_access(UserFactory()))
        response = self._post(api_client, active_opportunity, "suspend", {"usernames": [access.user.username]})
        assert response.status_code == 200
        access.refresh_from_db()
        assert access.suspended is True
