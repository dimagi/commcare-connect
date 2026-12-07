from unittest import mock

import pytest

from commcare_connect.data_export.tests.helpers import add_export_credentials, add_export_only_credentials
from commcare_connect.opportunity.services import DEFAULT_MESSAGE_TITLE
from commcare_connect.opportunity.tests.factories import OpportunityAccessFactory


@pytest.fixture
def send_message():
    with mock.patch("commcare_connect.opportunity.services.send_push_notification_task") as task:
        yield task.delay_on_commit


@pytest.fixture
def worker(active_opportunity):
    return OpportunityAccessFactory(opportunity=active_opportunity, accepted=True)


def _post(api_client, opportunity, payload):
    return api_client.post(f"/api/opportunities/{opportunity.opportunity_id}/workers/message/", payload, format="json")


@pytest.mark.django_db
class TestWorkerMessage:
    @pytest.mark.parametrize("caller", ["org_user_admin", "program_manager_org_user_admin", "all_org_access_user"])
    def test_sends_message(self, api_client, active_opportunity, worker, send_message, request, caller):
        suspended = OpportunityAccessFactory(opportunity=active_opportunity, accepted=True, suspended=True)
        api_client.force_authenticate(request.getfixturevalue(caller))
        usernames = [worker.user.username, suspended.user.username]

        response = _post(api_client, active_opportunity, {"usernames": usernames, "title": "Hi", "body": "Hello"})

        assert response.status_code == 202
        assert response.data == usernames
        user_ids, title, body = send_message.call_args.args
        assert set(user_ids) == {worker.user.pk, suspended.user.pk}
        assert (title, body) == ("Hi", "Hello")

    @pytest.mark.parametrize("payload_title", [{}, {"title": ""}])
    def test_default_title(self, api_client, active_opportunity, worker, org_user_admin, send_message, payload_title):
        api_client.force_authenticate(org_user_admin)

        response = _post(
            api_client, active_opportunity, {"usernames": [worker.user.username], "body": "Hello", **payload_title}
        )

        assert response.status_code == 202
        assert send_message.call_args.args[1] == DEFAULT_MESSAGE_TITLE

    def test_oauth_token_needs_write_scope(self, api_client, active_opportunity, worker, org_user_admin, send_message):
        payload = {"usernames": [worker.user.username], "body": "Hello"}
        add_export_only_credentials(api_client, org_user_admin)
        assert _post(api_client, active_opportunity, payload).status_code == 403
        send_message.assert_not_called()

        add_export_credentials(api_client, org_user_admin)
        assert _post(api_client, active_opportunity, payload).status_code == 202
        send_message.assert_called_once()

    def test_username_that_cannot_receive_sends_nothing(
        self, api_client, active_opportunity, worker, org_user_admin, send_message
    ):
        not_accepted = OpportunityAccessFactory(opportunity=active_opportunity, accepted=False)
        other_opportunity = OpportunityAccessFactory(accepted=True)
        api_client.force_authenticate(org_user_admin)
        usernames = [worker.user.username, not_accepted.user.username, "nobody", other_opportunity.user.username]

        response = _post(api_client, active_opportunity, {"usernames": usernames, "body": "Hello"})

        assert response.status_code == 400
        assert response.data["usernames"] == [not_accepted.user.username, "nobody", other_opportunity.user.username]
        send_message.assert_not_called()

    @pytest.mark.parametrize(
        "payload",
        [
            {"usernames": [], "body": "Hello"},
            {"usernames": [f"user{i}" for i in range(101)], "body": "Hello"},
            {"usernames": ["someone"]},
            {"usernames": ["someone"], "body": ""},
        ],
        ids=["no_usernames", "too_many_usernames", "no_body", "blank_body"],
    )
    def test_invalid_payload(self, api_client, active_opportunity, org_user_admin, send_message, payload):
        api_client.force_authenticate(org_user_admin)

        response = _post(api_client, active_opportunity, payload)

        assert response.status_code == 400
        send_message.assert_not_called()

    @pytest.mark.parametrize("caller", ["org_user_member", "program_manager_org_user_member", "unrelated_org_admin"])
    def test_non_admin_gets_404(self, api_client, active_opportunity, worker, send_message, request, caller):
        api_client.force_authenticate(request.getfixturevalue(caller))

        response = _post(api_client, active_opportunity, {"usernames": [worker.user.username], "body": "Hello"})

        assert response.status_code == 404
        send_message.assert_not_called()
