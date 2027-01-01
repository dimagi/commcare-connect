import datetime
import json
from unittest import mock
from unittest.mock import patch

import pytest
from django.contrib import messages
from django.contrib.auth.models import Permission
from django.contrib.messages.middleware import MessageMiddleware
from django.contrib.sessions.middleware import SessionMiddleware
from django.db import connection
from django.http import HttpRequest
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils.timezone import now

from commcare_connect.flags.tests.factories import FlagFactory, SwitchFactory
from commcare_connect.opportunity.models import OpportunityAccess, UserInviteStatus
from commcare_connect.opportunity.tests.factories import (
    OpportunityAccessFactory,
    OpportunityFactory,
    UserInviteFactory,
)
from commcare_connect.organization.models import Organization
from commcare_connect.users.forms import UserAdminChangeForm
from commcare_connect.users.helpers import CURRENT_ORG_SESSION_KEY
from commcare_connect.users.models import ConnectIDUserLink, User
from commcare_connect.users.tests.factories import MembershipFactory, UserFactory
from commcare_connect.users.views import (
    UpdateUserProfileView,
    UserRedirectView,
    UserToggleView,
    UserUpdateView,
    create_user_link_view,
)
from commcare_connect.utils.commcarehq_api import CommCareHQAPIException
from commcare_connect.utils.error_codes import ErrorCodes

pytestmark = pytest.mark.django_db


class TestUserUpdateView:
    """
    TODO:
        extracting view initialization code as class-scoped fixture
        would be great if only pytest-django supported non-function-scoped
        fixture db access -- this is a work-in-progress for now:
        https://github.com/pytest-dev/pytest-django/pull/258
    """

    def dummy_get_response(self, request: HttpRequest):
        return None

    def test_get_success_url(self, user: User, rf: RequestFactory):
        view = UserUpdateView()
        request = rf.get("/fake-url/")
        request.user = user

        view.request = request
        assert view.get_success_url() == "/accounts/email/"

    def test_get_object(self, user: User, rf: RequestFactory):
        view = UserUpdateView()
        request = rf.get("/fake-url/")
        request.user = user

        view.request = request

        assert view.get_object() == user

    def test_form_valid(self, user: User, rf: RequestFactory):
        view = UserUpdateView()
        request = rf.get("/fake-url/")

        # Add the session/message middleware to the request
        SessionMiddleware(self.dummy_get_response).process_request(request)
        MessageMiddleware(self.dummy_get_response).process_request(request)
        request.user = user

        view.request = request

        # Initialize the form
        form = UserAdminChangeForm()
        form.cleaned_data = {}
        form.instance = user
        view.form_valid(form)

        messages_sent = [m.message for m in messages.get_messages(request)]
        assert messages_sent == ["Information successfully updated"]


class TestUserRedirectView:
    def test_get_redirect_url(self, user: User, rf: RequestFactory):
        view = UserRedirectView()
        request = rf.get("/fake-url")
        request.user = user
        request.org = None

        view.request = request
        assert view.get_redirect_url() == "/no-organization/"

    def test_get_redirect_url_for_org_user(
        self, organization: Organization, org_user_member: User, rf: RequestFactory
    ):
        view = UserRedirectView()
        request = rf.get("/fake-url")
        request.user = org_user_member
        request.org = organization

        view.request = request
        assert view.get_redirect_url() == f"/a/{organization.slug}/opportunity/"


class TestChoosingAnOrganizationAfterLogin:
    @pytest.fixture
    def second_organization(self, org_user_member):
        return MembershipFactory(user=org_user_member, organization__name="Zebra Org").organization

    def test_someone_in_several_organizations_is_asked_to_pick_one(self, second_organization, org_user_member, client):
        client.force_login(org_user_member)
        response = client.get(reverse("users:redirect"))
        assert response.url == reverse("users:select_organization")

    def test_the_organization_they_last_opened_is_kept(self, second_organization, org_user_member, client):
        client.force_login(org_user_member)
        session = client.session
        session[CURRENT_ORG_SESSION_KEY] = second_organization.slug
        session.save()
        response = client.get(reverse("users:redirect"))
        assert response.url == reverse("opportunity:list", kwargs={"org_slug": second_organization.slug})

    def test_someone_who_left_the_remembered_organization_is_asked_to_pick_one(
        self, second_organization, org_user_member, client
    ):
        client.force_login(org_user_member)
        session = client.session
        session[CURRENT_ORG_SESSION_KEY] = MembershipFactory().organization.slug
        session.save()
        response = client.get(reverse("users:redirect"))
        assert response.url == reverse("users:select_organization")

    def test_picking_an_organization_opens_it(self, second_organization, org_user_member, client):
        client.force_login(org_user_member)
        response = client.get(reverse("users:select_organization"), {"organization": second_organization.slug})
        assert response.url == reverse("opportunity:list", kwargs={"org_slug": second_organization.slug})

    def test_an_organization_they_are_not_in_is_not_opened(self, second_organization, org_user_member, client):
        other = MembershipFactory().organization
        client.force_login(org_user_member)
        response = client.get(reverse("users:select_organization"), {"organization": other.slug})
        assert response.status_code == 200
        form = response.context["form"]
        assert "organization" in form.errors
        assert [org.name for org in form.fields["organization"].queryset] == sorted(
            org.name for org in Organization.objects.filter(members=org_user_member)
        )

    def test_the_first_visit_shows_no_error(self, second_organization, org_user_member, client):
        client.force_login(org_user_member)
        response = client.get(reverse("users:select_organization"))
        assert response.status_code == 200
        assert not response.context["form"].errors

    def test_someone_in_one_organization_is_not_asked(self, organization, org_user_member, client):
        client.force_login(org_user_member)
        response = client.get(reverse("users:select_organization"))
        assert response.url == reverse("users:redirect")


class TestCreateUserLinkView:
    def test_view(self, mobile_user: User, rf: RequestFactory):
        request = rf.post("/fake-url/", data={"commcare_username": "abc", "connect_username": mobile_user.username})
        request.user = mobile_user
        with mock.patch(
            "oauth2_provider.views.mixins.ClientProtectedResourceMixin.authenticate_client"
        ) as authenticate_client:
            authenticate_client.return_value = True
            response = create_user_link_view(request)
        user_link = ConnectIDUserLink.objects.get(user=mobile_user)
        assert response.status_code == 201
        assert user_link.commcare_username == "abc"


class TestInviteRedirectView:
    def test_redirects_to_play_store_with_opp_referrer(self, opportunity, client):
        opportunity_uuid = opportunity.opportunity_id
        url = reverse("users:invite_redirect", args=(opportunity_uuid,))

        response = client.get(url)

        expected = (
            "https://play.google.com/store/apps/details"
            f"?id=org.commcare.dalvik&hl=en_US&referrer=opp%3D{opportunity_uuid}"
        )
        assert response.status_code == 302
        assert response.url == expected


class TestRetrieveUserOTPView:
    @property
    def url(self):
        return reverse("users:connect_user_otp")

    def test_non_superuser_cannot_access_page(self, user, client):
        assert not user.is_superuser

        client.force_login(user)
        response = client.get(self.url)

        assert response.status_code == 403

    @pytest.mark.parametrize(
        "otp,expected_message",
        [
            pytest.param("1234", "The user's OTP is: 1234", id="otp_found"),
            pytest.param(
                None,
                "Failed to fetch OTP. Please make sure the number is correct "
                "and that the user has started their device seating process.",
                id="no_otp",
            ),
        ],
    )
    @patch("commcare_connect.users.views.get_user_otp")
    def test_otp_message(self, get_user_otp_mock, user, client, otp, expected_message):
        get_user_otp_mock.return_value = otp
        response = self._get_response(client, user)

        messages = list(response.context["messages"])
        assert str(messages[0]) == expected_message

    def _get_response(self, client, user):
        perm = Permission.objects.get(codename="otp_access")
        user.user_permissions.add(perm)

        client.force_login(user)
        return client.post(self.url, data={"phone_number": "+1234567890"}, follow=True)


@pytest.mark.django_db
class TestStartLearnAppView:
    @property
    def url(self):
        return reverse("users:start_learn_app")

    def _post(self, client, user, data, create_user_result=True):
        client.force_authenticate(user)
        with patch(
            "commcare_connect.users.helpers.create_hq_user_and_link", return_value=create_user_result
        ) as mock_create:
            response = client.post(self.url, data=data)
        return response, mock_create

    @pytest.mark.parametrize(
        "data, create_user_result, setup_access, expected_error",
        [
            # Case 1: Missing opportunity
            ({}, True, False, ErrorCodes.OPPORTUNITY_REQUIRED),
            # Case 2: HQ user creation fails
            (lambda opp: {"opportunity": opp.id}, False, True, ErrorCodes.FAILED_USER_CREATE),
            # Case 3: No access for the given opportunity
            (lambda opp: {"opportunity": opp.id}, True, False, ErrorCodes.NO_OPPORTUNITY_ACCESS),
        ],
    )
    def test_start_learning_errors(
        self,
        data,
        create_user_result,
        setup_access,
        expected_error,
        opportunity,
        user,
        api_client,
    ):
        if callable(data):
            data = data(opportunity)

        if setup_access:
            OpportunityAccessFactory(opportunity=opportunity, user=user)

        response, mock_create = self._post(
            api_client,
            user,
            data=data,
            create_user_result=create_user_result,
        )

        assert response.status_code == 400
        if expected_error == ErrorCodes.FAILED_USER_CREATE:
            mock_create.assert_called_once()
        else:
            mock_create.assert_not_called()
        assert response.json()["error_code"] == expected_error

    def test_hq_failure_is_reported_not_raised(self, opportunity, user, api_client):
        """HQ refusing to create the mobile worker, e.g. a key without "Edit Mobile Workers", is a 502 the app
        can show rather than a 500."""
        OpportunityAccessFactory(opportunity=opportunity, user=user)
        api_client.force_authenticate(user)
        with patch(
            "commcare_connect.users.helpers.create_hq_user_and_link",
            side_effect=CommCareHQAPIException("403 Error response while creating user"),
        ):
            response = api_client.post(self.url, data={"opportunity": opportunity.id})

        assert (response.status_code, response.json()) == (502, {"error_code": ErrorCodes.FAILED_USER_CREATE})

    def test_starts_learning_successfully(self, opportunity, user, api_client):
        access = OpportunityAccessFactory(opportunity=opportunity, user=user)
        UserInviteFactory(opportunity=opportunity, opportunity_access=access)

        response, mock_create = self._post(
            api_client,
            user,
            data={"opportunity": opportunity.id},
            create_user_result=True,
        )
        assert response.status_code == 200
        mock_create.assert_called_once()

    @pytest.mark.parametrize("already_started", [False, True])
    def test_start_learning_accepts_invite_in_one_update(self, already_started, user, api_client):
        started = now() - datetime.timedelta(days=1) if already_started else None
        access = OpportunityAccessFactory(user=user, accepted=False, date_learn_started=started, last_active=started)
        invite = UserInviteFactory(
            opportunity=access.opportunity, opportunity_access=access, status=UserInviteStatus.invited
        )

        with CaptureQueriesContext(connection) as queries:
            response, _ = self._post(api_client, user, data={"opportunity": access.opportunity_id})

        assert response.status_code == 200
        # pghistory prefixes each write with its context, so the UPDATE isn't at the start of the statement.
        access_update = f'UPDATE "{OpportunityAccess._meta.db_table}"'
        assert sum(access_update in query["sql"] for query in queries.captured_queries) == 1
        access.refresh_from_db()
        invite.refresh_from_db()
        assert access.accepted is True
        assert invite.status == UserInviteStatus.accepted
        if already_started:
            assert access.date_learn_started == started
        else:
            assert access.date_learn_started is not None
            assert access.last_active == access.date_learn_started

    def test_start_learning_keeps_changes_made_during_hq_call(self, user, api_client):
        """The access is read before the HQ call; a suspension committed while HQ responds must survive."""
        access = OpportunityAccessFactory(user=user, accepted=False, suspended=False)
        UserInviteFactory(opportunity=access.opportunity, opportunity_access=access)

        def suspend_during_hq_call(*args):
            OpportunityAccess.objects.filter(pk=access.pk).update(suspended=True)
            return True

        api_client.force_authenticate(user)
        with patch("commcare_connect.users.helpers.create_hq_user_and_link", side_effect=suspend_during_hq_call):
            response = api_client.post(self.url, data={"opportunity": access.opportunity_id})

        assert response.status_code == 200
        access.refresh_from_db()
        assert access.suspended is True
        assert access.accepted is True

    def test_start_learning_learn_less(self, user, api_client):
        opportunity = OpportunityFactory(learn_app=None)
        access = OpportunityAccessFactory(opportunity=opportunity, user=user, accepted=False)
        invite = UserInviteFactory(opportunity=opportunity, opportunity_access=access, status=UserInviteStatus.invited)

        response, mock_create = self._post(api_client, user, data={"opportunity": opportunity.id})

        assert (response.status_code, response.json()) == (400, {"error_code": ErrorCodes.NO_LEARN_APP})
        mock_create.assert_not_called()
        access.refresh_from_db()
        invite.refresh_from_db()
        assert access.accepted is False
        assert access.date_learn_started is None
        assert invite.status == UserInviteStatus.invited

    def test_start_learning_without_access_hides_learn_less(self, user, api_client):
        """A caller without access gets NO_OPPORTUNITY_ACCESS, not NO_LEARN_APP, so they can't tell how the
        opportunity is set up."""
        opportunity = OpportunityFactory(learn_app=None)

        response, mock_create = self._post(api_client, user, data={"opportunity": opportunity.id})

        assert (response.status_code, response.json()) == (400, {"error_code": ErrorCodes.NO_OPPORTUNITY_ACCESS})
        mock_create.assert_not_called()


class TestUserToggleView:
    def test_no_toggles(self, mobile_user: User, rf: RequestFactory):
        user_toggle_view = UserToggleView.as_view()
        request = rf.get("/fake-url/", data={"username": mobile_user.username})
        request.user = mobile_user
        with mock.patch(
            "oauth2_provider.views.mixins.ClientProtectedResourceMixin.authenticate_client"
        ) as authenticate_client:
            authenticate_client.return_value = True
            response = user_toggle_view(request)
        data = json.loads(response.content)

        assert response.status_code == 200
        assert "toggles" in data
        assert data["toggles"] == []

    def test_toggles(self, mobile_user: User, rf: RequestFactory):
        SwitchFactory(name="TEST_SWITCH")
        FlagFactory(name="TEST_FLAG", everyone=True)
        FlagFactory(name="TEST_FLAG_INACTIVE", everyone=False)
        user_toggle_view = UserToggleView.as_view()
        request = rf.get("/fake-url/", data={"username": mobile_user.username})
        request.user = mobile_user
        with mock.patch(
            "oauth2_provider.views.mixins.ClientProtectedResourceMixin.authenticate_client"
        ) as authenticate_client:
            authenticate_client.return_value = True
            response = user_toggle_view(request)
        data = json.loads(response.content)

        assert response.status_code == 200
        assert "toggles" in data
        # Convert to dict for easier lookup
        toggles_dict = {toggle["name"]: toggle for toggle in data["toggles"]}

        # Test switch
        assert "TEST_SWITCH" in toggles_dict
        switch_response = toggles_dict["TEST_SWITCH"]
        assert switch_response["active"] is True
        assert "created" in switch_response
        assert "modified" in switch_response

        # Test active flag
        assert "TEST_FLAG" in toggles_dict
        flag_response = toggles_dict["TEST_FLAG"]
        assert flag_response["active"] is True
        assert "created" in flag_response
        assert "modified" in flag_response

        # Test inactive flag
        assert "TEST_FLAG_INACTIVE" in toggles_dict
        inactive_flag_response = toggles_dict["TEST_FLAG_INACTIVE"]
        assert inactive_flag_response["active"] is False
        assert "created" in inactive_flag_response
        assert "modified" in inactive_flag_response


class TestPermissionManagement:
    """Tests for the internal permission management page."""

    @pytest.fixture
    def admin_user(self):
        user = UserFactory(email="admin@dimagi.com")
        perm = Permission.objects.get(codename="manage_internal_permissions")
        user.user_permissions.add(perm)
        return user

    @pytest.fixture
    def target_user(self):
        return UserFactory(email="target@example.com")

    @property
    def page_url(self):
        return reverse("users:permission_management")

    @property
    def search_url(self):
        return reverse("users:permission_management_search")

    @property
    def update_url(self):
        return reverse("users:permission_management_update")

    def test_unauthenticated_user_cannot_access(self, client):
        response = client.get(self.page_url)
        assert response.status_code == 302  # redirect to login

    def test_user_without_permission_gets_403(self, user, client):
        client.force_login(user)
        response = client.get(self.page_url)
        assert response.status_code == 403

    def test_user_without_permission_gets_403_on_search(self, user, client):
        client.force_login(user)
        response = client.get(self.search_url, {"email": "test@example.com"})
        assert response.status_code == 403

    def test_user_without_permission_gets_403_on_update(self, user, client):
        client.force_login(user)
        response = client.post(self.update_url, {"user_id": user.id})
        assert response.status_code == 403

    def test_admin_can_access_page(self, admin_user, client):
        client.force_login(admin_user)
        response = client.get(self.page_url)
        assert response.status_code == 200

    def test_search_finds_user_by_email(self, admin_user, target_user, client):
        client.force_login(admin_user)
        response = client.get(self.search_url, {"email": target_user.email})
        assert response.status_code == 200
        assert target_user.email in response.content.decode()

    def test_search_case_insensitive(self, admin_user, target_user, client):
        client.force_login(admin_user)
        response = client.get(self.search_url, {"email": target_user.email.upper()})
        assert response.status_code == 200
        assert target_user.email in response.content.decode()

    def test_search_no_match(self, admin_user, client):
        client.force_login(admin_user)
        response = client.get(self.search_url, {"email": "nonexistent@example.com"})
        assert response.status_code == 200
        assert "No user found" in response.content.decode()

    def test_grant_permission(self, admin_user, target_user, client):
        client.force_login(admin_user)
        response = client.post(
            self.update_url,
            {"user_id": target_user.id, "permissions": ["otp_access"]},
        )
        assert response.status_code == 200
        # Re-fetch to clear cached permissions
        target_user = User.objects.get(pk=target_user.pk)
        assert target_user.has_perm("users.otp_access")

    def test_revoke_permission(self, admin_user, target_user, client):
        perm = Permission.objects.get(codename="otp_access")
        target_user.user_permissions.add(perm)
        client.force_login(admin_user)
        response = client.post(
            self.update_url,
            {"user_id": target_user.id},
        )
        assert response.status_code == 200
        # Re-fetch to clear cached permissions
        target_user = User.objects.get(pk=target_user.pk)
        assert not target_user.has_perm("users.otp_access")

    def test_revoke_one_of_multiple_permissions(self, admin_user, target_user, client):
        otp_perm = Permission.objects.get(codename="otp_access")
        demo_perm = Permission.objects.get(codename="demo_users_access")
        target_user.user_permissions.add(otp_perm, demo_perm)
        client.force_login(admin_user)
        # Keep otp_access, remove demo_users_access
        response = client.post(
            self.update_url,
            {"user_id": target_user.id, "permissions": ["otp_access"]},
        )
        assert response.status_code == 200
        target_user = User.objects.get(pk=target_user.pk)
        assert target_user.has_perm("users.otp_access")
        assert not target_user.has_perm("users.demo_users_access")

    def test_cannot_remove_own_manage_permission(self, admin_user, client):
        client.force_login(admin_user)
        # POST without manage_internal_permissions in the list — should not remove it from self
        # but other submitted permissions should still be applied
        response = client.post(
            self.update_url,
            {"user_id": admin_user.id, "permissions": ["otp_access"]},
        )
        assert response.status_code == 200
        admin_user = User.objects.get(pk=admin_user.pk)
        assert admin_user.has_perm("users.manage_internal_permissions")
        assert admin_user.has_perm("users.otp_access")

    def test_internal_features_shows_permission_management_card(self, admin_user, client):
        client.force_login(admin_user)
        response = client.get(reverse("users:internal_features"))
        assert response.status_code == 200
        assert "Permission Management" in response.content.decode()


class TestUpdateUserProfileView:
    def _post(self, rf, data):
        request = rf.post("/fake-url/", data=data)
        with mock.patch(
            "oauth2_provider.views.mixins.ClientProtectedResourceMixin.authenticate_client"
        ) as authenticate_client:
            authenticate_client.return_value = True
            return UpdateUserProfileView.as_view()(request)

    @pytest.mark.parametrize("name", ["New Name", "  New Name  "], ids=["plain", "padded"])
    def test_updates_name(self, mobile_user: User, rf: RequestFactory, name):
        response = self._post(rf, {"username": mobile_user.username, "name": name})

        mobile_user.refresh_from_db()
        assert response.status_code == 200
        assert json.loads(response.content) == {"updated": True}
        assert mobile_user.name == "New Name"

    def test_unknown_username_reports_no_update(self, rf: RequestFactory):
        response = self._post(rf, {"username": "not-a-connectid-user", "name": "New Name"})

        assert response.status_code == 200
        assert json.loads(response.content) == {"updated": False}

    @pytest.mark.parametrize(
        "data",
        [
            {"name": "New Name"},
            {"username": "   ", "name": "New Name"},
            {"username": "a-worker"},
            {"username": "a-worker", "name": "   "},
        ],
        ids=["no_username", "blank_username", "no_name", "blank_name"],
    )
    def test_invalid_data_is_a_bad_request(self, rf: RequestFactory, data):
        worker = UserFactory(username="a-worker", name="Old Name")

        response = self._post(rf, data)

        worker.refresh_from_db()
        assert response.status_code == 400
        assert worker.name == "Old Name"


class TestSMSStatusCallbackView:
    url = "/users/sms_status_callback/"

    def test_missing_message_sid_returns_400(self, client):
        invites = UserInviteFactory.create_batch(3, message_sid=None, status=UserInviteStatus.invited)
        response = client.post(self.url, {"MessageStatus": "delivered"})
        assert response.status_code == 400
        for invite in invites:
            invite.refresh_from_db()
            assert invite.status == UserInviteStatus.invited

    def test_empty_body_returns_400(self, client):
        UserInviteFactory.create_batch(2, message_sid=None)
        response = client.post(self.url, {})
        assert response.status_code == 400

    def test_delivered_updates_invite(self, client):
        invite = UserInviteFactory(message_sid="SM123", status=UserInviteStatus.invited)
        response = client.post(self.url, {"MessageSid": "SM123", "MessageStatus": "delivered"})
        assert response.status_code == 200
        invite.refresh_from_db()
        assert invite.status == UserInviteStatus.sms_delivered
        assert invite.notification_date is not None

    def test_unknown_message_sid_returns_404(self, client):
        response = client.post(self.url, {"MessageSid": "SM-unknown", "MessageStatus": "delivered"})
        assert response.status_code == 404
