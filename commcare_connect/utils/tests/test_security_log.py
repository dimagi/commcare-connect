import logging
from types import SimpleNamespace

import pytest
from allauth.account import signals as account_signals
from allauth.account.models import EmailAddress
from django.contrib import admin
from django.contrib.auth.signals import user_login_failed
from django.core.files.storage import FileSystemStorage
from django.urls import reverse
from oauth2_provider.signals import app_authorized

from commcare_connect.data_export.tests.helpers import add_export_credentials, export_url
from commcare_connect.users.tests.factories import UserFactory
from commcare_connect.utils import celery, request_context
from commcare_connect.utils.security_log import log_security_event

LOGGER = "connect.security"
PASSWORD = "correct-horse-battery-staple"


@pytest.fixture(autouse=True)
def capture(caplog):
    caplog.set_level(logging.INFO, logger=LOGGER)


@pytest.fixture
def password_user(db):
    user = UserFactory(password=PASSWORD)
    EmailAddress.objects.create(user=user, email=user.email, verified=True, primary=True)
    return user


def events(caplog, name=None):
    logged = [r.security_event for r in caplog.records if r.name == LOGGER]
    return [e for e in logged if name is None or e["event"] == name]


def denied_as_not_found(response, caplog, user):
    """Checks that `user` got a 404 that was logged as a refusal, and returns the one event it logged."""
    assert response.status_code == 404
    [event] = events(caplog)
    assert event["event"] == "permission_denied"
    assert event["status"] == 404
    assert event["actor_id"] == user.pk
    return event


class TestLogSecurityEvent:
    def test_outside_a_request_logs_only_its_own_fields(self, caplog):
        log_security_event("password_changed", logging.INFO, user_id=7)

        [record] = [r for r in caplog.records if r.name == LOGGER]
        assert record.security_event == {"event": "password_changed", "user_id": 7}
        assert record.getMessage() == "security_event event=password_changed user_id=7"
        assert record.levelno == logging.INFO

    def test_fields_that_are_none_are_left_out(self, caplog):
        log_security_event("login_failed", user_id=None, method="email")

        assert events(caplog) == [{"event": "login_failed", "method": "email"}]

    @pytest.mark.parametrize("value", ["a b", "x\nWARNING forged", "a=b", "", "x" * 65, "someone@example.com"])
    def test_text_that_is_not_a_plain_token_is_masked(self, caplog, value):
        log_security_event("login_failed", username=value)

        [record] = [r for r in caplog.records if r.name == LOGGER]
        assert record.security_event["username"] == "?"
        assert "\n" not in record.getMessage()
        assert "forged" not in record.getMessage()


class TestClientIp:
    def ip(self, rf, forwarded_for=None, remote_addr="10.0.0.9"):
        extra = {"REMOTE_ADDR": remote_addr}
        if forwarded_for is not None:
            extra["HTTP_X_FORWARDED_FOR"] = forwarded_for
        return request_context.client_ip(rf.get("/", **extra))

    def test_client_supplied_forwarded_for_entries_are_ignored(self, rf, settings):
        settings.ALLAUTH_TRUSTED_PROXY_COUNT = 2
        # The client sent "1.2.3.4", the load balancer appended the client's address, Traefik the balancer's.
        assert self.ip(rf, "1.2.3.4, 203.0.113.7, 10.0.0.5") == "203.0.113.7"

    def test_forwarded_for_is_ignored_without_trusted_proxies(self, rf, settings):
        settings.ALLAUTH_TRUSTED_PROXY_COUNT = 0
        assert self.ip(rf, "1.2.3.4") == "10.0.0.9"

    def test_fewer_hops_than_trusted_proxies_uses_remote_addr(self, rf, settings):
        settings.ALLAUTH_TRUSTED_PROXY_COUNT = 3
        assert self.ip(rf, "1.2.3.4, 203.0.113.7") == "10.0.0.9"

    def test_ipv6(self, rf, settings):
        settings.ALLAUTH_TRUSTED_PROXY_COUNT = 1
        assert self.ip(rf, "2001:db8::1") == "2001:db8::1"

    @pytest.mark.parametrize("value", ["fe80::1%eth0 user_id=1", "fe80::1%x\nWARNING forged", "evil\nWARNING forged"])
    def test_text_that_is_not_a_plain_address_is_masked(self, rf, settings, value):
        # ipaddress accepts any text after "%" as an IPv6 scope ID, newlines included.
        settings.ALLAUTH_TRUSTED_PROXY_COUNT = 1
        assert self.ip(rf, value) == "?"


@pytest.mark.django_db
class TestLogins:
    def login(self, client, login, password):
        return client.post(reverse("account_login"), {"login": login, "password": password})

    def test_wrong_password_logs_the_username_once(self, client, password_user, caplog):
        self.login(client, password_user.username, "wrong")

        [event] = events(caplog)
        assert event["event"] == "login_failed"
        assert event["username"] == password_user.username
        assert event["route"] == "/accounts/login/"
        assert len(event["request_id"]) == 16
        assert "wrong" not in caplog.text

    def test_wrong_password_for_an_email_logs_the_account_and_not_the_address(self, client, password_user, caplog):
        self.login(client, password_user.email, "wrong")

        [event] = events(caplog)
        assert event["event"] == "login_failed"
        assert event["user_id"] == password_user.pk
        assert event["method"] == "email"
        assert "username" not in event
        assert password_user.email not in caplog.text

    def test_wrong_password_for_a_secondary_email_logs_the_account(self, client, password_user, caplog):
        EmailAddress.objects.create(user=password_user, email="alias@example.com", verified=True)

        self.login(client, "alias@example.com", "wrong")

        [event] = events(caplog)
        assert event["user_id"] == password_user.pk

    def test_an_email_two_accounts_hold_logs_the_one_that_verified_it(self, client, password_user, caplog):
        EmailAddress.objects.create(user=UserFactory(), email="shared@example.com", verified=False)
        EmailAddress.objects.create(user=password_user, email="shared@example.com", verified=True)

        self.login(client, "shared@example.com", "wrong")

        [event] = events(caplog)
        assert event["user_id"] == password_user.pk

    @pytest.mark.parametrize(
        "login", ["+12025550123", "202 555 0123", "(202) 555-0123", "+12025550123x9", "202 555 0123 ext. 9"]
    )
    def test_a_phone_number_typed_as_the_username_is_not_logged(self, caplog, login):
        user_login_failed.send(sender=None, credentials={"username": login, "password": "wrong"})

        assert events(caplog) == [{"event": "login_failed", "method": "phone"}]

    def test_a_forged_username_is_masked(self, client, caplog):
        self.login(client, "x\nWARNING forged line", "wrong")

        [event] = events(caplog, "login_failed")
        assert event["username"] == "?"
        assert "forged" not in caplog.text

    def test_login_and_logout(self, client, password_user, caplog):
        self.login(client, password_user.username, PASSWORD)
        client.post(reverse("account_logout"))

        assert [(e["event"], e["user_id"]) for e in events(caplog)] == [
            ("login_succeeded", password_user.pk),
            ("logout", password_user.pk),
        ]
        assert PASSWORD not in caplog.text

    def test_password_change(self, client, password_user, caplog):
        client.force_login(password_user)
        caplog.clear()
        new_password = "another-correct-horse-9"
        client.post(
            reverse("account_change_password"),
            {"oldpassword": PASSWORD, "password1": new_password, "password2": new_password},
        )

        assert [e["user_id"] for e in events(caplog, "password_changed")] == [password_user.pk]
        assert new_password not in caplog.text

    def test_digits_that_are_a_username_log_the_account(self, caplog):
        user = UserFactory(username="20255501")

        user_login_failed.send(sender=None, credentials={"username": user.username, "password": "wrong"})

        assert events(caplog) == [{"event": "login_failed", "user_id": user.pk, "method": "username"}]

    def test_the_context_is_closed_after_the_request(self, client):
        client.get(reverse("account_login"))

        assert request_context.current() is None


@pytest.mark.django_db
class TestRefusedRequests:
    def test_a_page_the_user_may_not_see_is_a_404_with_an_event(self, client, user, opportunity, caplog):
        client.force_login(user)
        caplog.clear()
        url = reverse("opportunity:detail", args=(opportunity.organization.slug, opportunity.opportunity_id))

        response = client.get(url, HTTP_X_FORWARDED_FOR="203.0.113.7")

        event = denied_as_not_found(response, caplog, user)
        assert event["org"] == opportunity.organization.slug
        assert event["opp_id"] == str(opportunity.opportunity_id)
        assert "route" in event

    def test_an_opportunity_that_does_not_exist_is_logged_whichever_decorator_runs_first(
        self, client, user, organization, caplog
    ):
        client.force_login(user)
        caplog.clear()
        missing = "3eb3f5f2-7575-4ffb-b788-841013f20b6a"

        # opportunity_required sits above the access gate on this view, so it is the one to answer.
        response = client.get(
            reverse("opportunity:audit:audit_report_detail", args=(organization.slug, missing, missing))
        )

        denied_as_not_found(response, caplog, user)

    def test_a_page_that_does_not_exist_logs_nothing(self, client, user, caplog):
        client.force_login(user)
        caplog.clear()

        assert client.get("/no/such/page/").status_code == 404
        assert events(caplog) == []

    def test_a_403_nothing_else_logged_gets_request_denied(self, client, user, caplog):
        client.force_login(user)
        caplog.clear()

        response = client.get(reverse("reports:delivery_stats_report"))

        assert response.status_code == 403
        [event] = events(caplog)
        assert event["event"] == "request_denied"
        assert event["status"] == 403
        assert event["actor_id"] == user.pk

    def test_api_without_credentials(self, api_client, opportunity, caplog):
        response = api_client.get(export_url("opportunity_user_data", opportunity.pk))

        assert response.status_code == 401
        [event] = events(caplog)
        assert event["event"] == "auth_failed"
        assert event["reason"] == "not_authenticated"

    def test_api_permission_denied_names_the_caller_and_how_they_authenticated(
        self, api_client, user, opportunity, caplog
    ):
        api_client.force_login(user)  # A session, so no OAuth token and no export scope.
        caplog.clear()

        response = api_client.get(export_url("opportunity_user_data", opportunity.pk))

        assert response.status_code == 403
        [event] = events(caplog)
        assert event["event"] == "permission_denied"
        assert event["reason"] == "permission_denied"
        assert event["auth"] == "SessionAuthentication"
        assert event["actor_id"] == user.pk

    def test_bad_health_check_token(self, client, settings, caplog):
        settings.HEALTH_CHECK_TOKENS = ["secret"]

        response = client.get("/status/?token=wrong")

        assert response.status_code == 404
        [event] = events(caplog)
        assert event["event"] == "health_check_denied"
        assert "wrong" not in caplog.text

    def test_unknown_health_check_subset_logs_nothing(self, client, settings, caplog):
        settings.HEALTH_CHECK_TOKENS = []  # A token set in .env would make this a refusal.
        assert client.get("/status/nope/").status_code == 404
        assert events(caplog) == []

    def test_an_opportunity_api_write_the_user_may_not_make_is_a_refusal(self, api_client, user, opportunity, caplog):
        api_client.force_authenticate(user)

        response = api_client.post(
            f"/api/opportunities/{opportunity.opportunity_id}/workers/message/",
            {"usernames": ["someone"], "body": "Hello"},
            format="json",
        )

        denied_as_not_found(response, caplog, user)


@pytest.mark.django_db
class TestDataExports:
    def test_export_api_logs_who_took_which_opportunity(self, api_client, org_user_member, opportunity, caplog):
        add_export_credentials(api_client, org_user_member)

        response = api_client.get(export_url("opportunity_user_data", opportunity.pk))

        assert response.status_code == 200
        [event] = events(caplog)
        assert event["event"] == "data_exported"
        assert event["export"] == "OpportunityUserDataView"
        assert event["opp_id"] == opportunity.pk
        assert event["actor_id"] == org_user_member.pk

    def test_an_export_of_someone_elses_opportunity_is_a_refusal(self, api_client, user, opportunity, caplog):
        add_export_credentials(api_client, user)

        response = api_client.get(export_url("opportunity_user_data", opportunity.pk))

        event = denied_as_not_found(response, caplog, user)
        assert event["opp_id"] == opportunity.pk

    def test_an_export_of_an_opportunity_that_does_not_exist_logs_nothing(self, api_client, user, caplog):
        add_export_credentials(api_client, user)

        response = api_client.get(export_url("opportunity_user_data", 987654))

        assert response.status_code == 404
        assert events(caplog) == []

    def test_downloading_a_generated_file_names_the_task_that_built_it(self, monkeypatch, tmp_path, caplog):
        (tmp_path / "export.csv").write_text("a,b\n")
        task = SimpleNamespace(
            status=celery.CELERY_TASK_SUCCESS,
            result="export.csv",
            name="commcare_connect.opportunity.tasks.generate_visit_export",
        )
        monkeypatch.setattr(celery, "AsyncResult", lambda task_id: task)
        monkeypatch.setattr(celery, "get_export_storage", lambda: FileSystemStorage(location=tmp_path))

        celery.download_export_file("task-id", "visits", opportunity_id=41)

        assert events(caplog) == [{"event": "data_exported", "export": "generate_visit_export", "opportunity_id": 41}]


@pytest.mark.django_db
class TestAccountSignals:
    def test_oauth_token_issued(self, user, caplog):
        token = SimpleNamespace(user_id=user.pk, application=SimpleNamespace(client_id="abc123"))

        app_authorized.send(sender=None, request=None, token=token)

        assert events(caplog) == [{"event": "oauth_token_issued", "user_id": user.pk, "client_id": "abc123"}]

    def test_oauth_token_without_an_application(self, user, caplog):
        app_authorized.send(sender=None, request=None, token=SimpleNamespace(user_id=user.pk, application=None))

        assert events(caplog) == [{"event": "oauth_token_issued", "user_id": user.pk}]

    @pytest.mark.parametrize(
        "signal,expected",
        [
            (account_signals.password_reset, {"event": "password_reset"}),
            (account_signals.password_set, {"event": "password_changed"}),
            (account_signals.email_added, {"event": "email_changed", "change": "added"}),
            (account_signals.email_removed, {"event": "email_changed", "change": "removed"}),
            (account_signals.email_changed, {"event": "email_changed", "change": "changed"}),
        ],
    )
    def test_credential_changes(self, user, caplog, signal, expected):
        signal.send(sender=type(user), request=None, user=user)

        [event] = events(caplog)
        assert event == {"event": expected["event"], "user_id": user.pk, **expected}


@pytest.mark.django_db
class TestAdminCredentialChanges:
    """The Django admin changes credentials without allauth, so without its signals."""

    def test_password_change(self, admin_client, admin_user, user, caplog):
        caplog.clear()
        new_password = "another-correct-horse-9"

        response = admin_client.post(
            reverse("admin:auth_user_password_change", args=(user.pk,)),
            {"password1": new_password, "password2": new_password, "usable_password": "true"},
        )

        assert response.status_code == 302
        [event] = events(caplog)
        assert event["event"] == "password_changed"
        assert event["user_id"] == user.pk
        assert event["actor_id"] == admin_user.pk
        assert new_password not in caplog.text

    def test_a_rejected_password_change_logs_nothing(self, admin_client, user, caplog):
        caplog.clear()

        admin_client.post(
            reverse("admin:auth_user_password_change", args=(user.pk,)),
            {"password1": "one-password-1", "password2": "a-different-one-2", "usable_password": "true"},
        )

        assert events(caplog) == []

    def test_a_submission_django_redirects_without_saving_logs_nothing(self, admin_client, user, caplog):
        caplog.clear()

        # Asks to disable the password without the button that confirms it.
        response = admin_client.post(
            reverse("admin:auth_user_password_change", args=(user.pk,)), {"usable_password": "false"}
        )

        assert response.status_code == 302
        assert events(caplog) == []

    @pytest.fixture
    def save_in_admin(self, rf, admin_user, user):
        """Saves `user` through the user admin as `admin_user`, with a form that changed the given fields."""

        def save(changed_fields):
            request = rf.post("/")
            request.user = admin_user
            form = SimpleNamespace(changed_data=changed_fields)
            admin.site._registry[type(user)].save_model(request, user, form, change=True)

        return save

    def test_email_change(self, save_in_admin, user, caplog):
        save_in_admin(["email"])

        assert events(caplog) == [{"event": "email_changed", "user_id": user.pk, "change": "changed"}]
        assert user.email not in caplog.text

    def test_a_change_to_another_field_logs_nothing(self, save_in_admin, caplog):
        save_in_admin(["name"])

        assert events(caplog) == []
