import json
import logging
from unittest.mock import patch

import pytest
from django.test import RequestFactory

from commcare_connect.commcarehq.views import (
    OptionsUnavailable,
    application_options,
    domain_options,
    get_users_api_key,
    render_options,
)
from commcare_connect.opportunity.tests.factories import HQApiKeyFactory, OpportunityFactory
from commcare_connect.utils.commcarehq_api import CommCareHQAccessDenied, CommCareHQAPIException

APP_1 = {"id": "app1", "name": "App 1"}
APP_2 = {"id": "app2", "name": "App 2"}


@pytest.fixture
def api_key(db):
    return HQApiKeyFactory()


def _unavailable_message(build_options, *args):
    with pytest.raises(OptionsUnavailable) as exc_info:
        build_options(*args)
    return str(exc_info.value.message)


@pytest.mark.parametrize(
    "error, message",
    [
        (CommCareHQAccessDenied("401"), "refused this API key"),
        (CommCareHQAPIException("500"), "Couldn't load domains"),
    ],
)
def test_domain_options_on_hq_error(api_key, error, message):
    with patch("commcare_connect.commcarehq.views.get_domains_for_user", side_effect=error):
        assert message in _unavailable_message(domain_options, api_key)


def test_domain_options_when_key_sees_no_domains(api_key):
    with patch("commcare_connect.commcarehq.views.get_domains_for_user", return_value=[]):
        assert "No project spaces" in _unavailable_message(domain_options, api_key)


def test_domain_options_lists_domains(api_key):
    with patch("commcare_connect.commcarehq.views.get_domains_for_user", return_value=["dom1", "dom2"]):
        assert domain_options(api_key)[1:] == [("dom1", "dom1"), ("dom2", "dom2")]


@pytest.mark.parametrize(
    "error, message",
    [
        (CommCareHQAccessDenied("403"), "refused access to this project space's apps"),
        (CommCareHQAPIException("no answer within 25s"), "Couldn't load apps"),
    ],
)
def test_application_options_on_hq_error(api_key, error, message):
    with patch("commcare_connect.commcarehq.views.get_applications_for_user_by_domain", side_effect=error):
        assert message in _unavailable_message(application_options, api_key, "dom")


def test_application_options_when_space_has_no_apps(api_key):
    with patch("commcare_connect.commcarehq.views.get_applications_for_user_by_domain", return_value=[]):
        assert "No apps found" in _unavailable_message(application_options, api_key, "dom")


@pytest.mark.parametrize(
    "opportunity_kwargs",
    [
        {"learn_app__cc_domain": "dom", "learn_app__cc_app_id": "app1"},
        # A learn-less opportunity has only its Deliver app to leave out.
        {"learn_app": None, "deliver_app__cc_domain": "dom", "deliver_app__cc_app_id": "app1"},
    ],
    ids=["learn_app", "learn_less"],
)
def test_application_options_leaves_out_apps_used_by_active_opportunities(api_key, opportunity_kwargs):
    OpportunityFactory(active=True, **opportunity_kwargs)
    with patch("commcare_connect.commcarehq.views.get_applications_for_user_by_domain", return_value=[APP_1, APP_2]):
        assert application_options(api_key, "dom")[1:] == [(json.dumps(APP_2), "App 2")]


def test_application_options_keeps_the_apps_of_the_opportunity_being_edited(api_key):
    opportunity = OpportunityFactory(active=True, deliver_app__cc_domain="dom", deliver_app__cc_app_id="app1")
    with patch("commcare_connect.commcarehq.views.get_applications_for_user_by_domain", return_value=[APP_1, APP_2]):
        options = application_options(api_key, "dom", editing_opportunity_id=str(opportunity.opportunity_id))
    assert options[1:] == [(json.dumps(APP_1), "App 1"), (json.dumps(APP_2), "App 2")]


@pytest.mark.parametrize("editing_opportunity_id", ["", "not-a-uuid"])
def test_application_options_ignores_an_editing_opportunity_id_that_is_not_a_uuid(api_key, editing_opportunity_id):
    OpportunityFactory(active=True, deliver_app__cc_domain="dom", deliver_app__cc_app_id="app1")
    with patch("commcare_connect.commcarehq.views.get_applications_for_user_by_domain", return_value=[APP_1, APP_2]):
        options = application_options(api_key, "dom", editing_opportunity_id=editing_opportunity_id)
    assert options[1:] == [(json.dumps(APP_2), "App 2")]


def test_application_options_when_every_app_is_used(api_key):
    OpportunityFactory(active=True, learn_app__cc_domain="dom", learn_app__cc_app_id="app1")
    with patch("commcare_connect.commcarehq.views.get_applications_for_user_by_domain", return_value=[APP_1]):
        assert "already used" in _unavailable_message(application_options, api_key, "dom")


@pytest.mark.parametrize("domain", ["../../oauth", "dom/x", "dom#frag", "dom?x=1", ".."])
def test_application_options_does_not_send_a_domain_that_is_not_a_project_space_to_hq(api_key, domain):
    with patch("commcare_connect.commcarehq.views.get_applications_for_user_by_domain") as get_apps:
        assert "isn't a valid project space name" in _unavailable_message(application_options, api_key, domain)
    get_apps.assert_not_called()


@pytest.mark.parametrize(
    "error, level", [(CommCareHQAccessDenied("401"), logging.WARNING), (CommCareHQAPIException("500"), logging.ERROR)]
)
def test_hq_failures_log_at_error_and_refusals_at_warning(api_key, caplog, error, level):
    """Sentry only records errors: a refused key is the user's to fix, HQ failing is ours to hear about."""
    with patch("commcare_connect.commcarehq.views.get_domains_for_user", side_effect=error):
        with pytest.raises(OptionsUnavailable):
            domain_options(api_key)
    assert [record.levelno for record in caplog.records] == [level]


def test_get_users_api_key_when_key_is_not_the_users(api_key, user):
    request = RequestFactory().get("/")
    request.user = user  # not the key's owner
    message = _unavailable_message(get_users_api_key, request, api_key.hq_server_id, api_key.pk)
    assert "your own API keys" in message


@pytest.mark.parametrize("hq_server, api_key_id", [("1", "abc"), ("abc", "1")])
def test_get_users_api_key_when_an_id_is_not_a_number(db, user, hq_server, api_key_id):
    request = RequestFactory().get("/")
    request.user = user
    with pytest.raises(OptionsUnavailable):
        get_users_api_key(request, hq_server, api_key_id)


def test_get_users_api_key_returns_the_users_key(api_key):
    request = RequestFactory().get("/")
    request.user = api_key.user
    assert get_users_api_key(request, api_key.hq_server_id, api_key.pk) == api_key


def test_render_options():
    response = render_options([("", "Pick one"), ("a", "A")])
    assert response.status_code == 200
    assert response.content.decode().strip() == '<option value="">Pick one</option><option value="a">A</option>'
