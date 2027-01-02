import asyncio
from types import SimpleNamespace

import httpx
import pytest

from commcare_connect.opportunity.tests.factories import HQApiKeyFactory
from commcare_connect.utils import commcarehq_api
from commcare_connect.utils.commcarehq_api import (
    CommCareHQAccessDenied,
    CommCareHQAPIException,
    app_path,
    check_api_key_access,
    get_app_structure,
    get_applications_for_user_by_domain,
    get_domains_for_user,
    is_valid_hq_domain_name,
)

APP_URL = "{url}/a/dom/api/v0.5/application/{app_id}/"


@pytest.mark.django_db
class TestAppAccessErrors:
    @pytest.fixture
    def key(self):
        return HQApiKeyFactory()

    def _mock(self, httpx_mock, key, app_id, **response):
        httpx_mock.add_response(url=APP_URL.format(url=key.hq_server.url, app_id=app_id), **response)

    def test_none_for_each_app_the_key_can_fetch(self, httpx_mock, key):
        self._mock(httpx_mock, key, "app1", json={"id": "app1"})
        self._mock(httpx_mock, key, "app2", json={"id": "app2"})
        assert check_api_key_access(key, [app_path("dom", "app1"), app_path("dom", "app2")]) == [None, None]

    @pytest.mark.parametrize(
        "status, access_denied",
        [(401, True), (403, True), (404, True), (429, False), (500, False), (502, False), (503, False)],
    )
    def test_only_refusals_are_access_denied(self, httpx_mock, key, status, access_denied):
        self._mock(httpx_mock, key, "app1", json={})
        self._mock(httpx_mock, key, "app2", status_code=status)
        ok, error = check_api_key_access(key, [app_path("dom", "app1"), app_path("dom", "app2")])
        assert ok is None
        assert str(status) in str(error)
        assert isinstance(error, CommCareHQAccessDenied) is access_denied

    def test_transport_error_is_not_access_denied(self, httpx_mock, key):
        httpx_mock.add_exception(httpx.ConnectTimeout("timed out"))
        [error] = check_api_key_access(key, [app_path("dom", "app1")])
        assert error is not None
        assert not isinstance(error, CommCareHQAccessDenied)

    @pytest.mark.parametrize("url", ["http://[::1", "http://example.com:99999"])
    def test_a_malformed_server_url_is_returned_not_raised(self, key, url):
        """httpx raises these outside RequestError, so the check must not let them escape as a 500."""
        key.hq_server.url = url
        errors = check_api_key_access(key, [app_path("dom", "app1"), app_path("dom", "app2")])
        assert len(errors) == 2
        assert all(error is not None and not isinstance(error, CommCareHQAccessDenied) for error in errors)

    def test_a_key_with_a_non_ascii_character_is_returned_not_raised(self, key):
        """httpx can only send ASCII headers, so a key pasted with a zero-width space must not cause a 500."""
        key.api_key = "secret\u200b"
        errors = check_api_key_access(key, [app_path("dom", "app1"), app_path("dom", "app2")])
        assert len(errors) == 2
        assert all(isinstance(error, CommCareHQAPIException) for error in errors)
        assert "secret" not in str(errors[0])

    def test_a_check_that_outlasts_the_deadline_is_not_access_denied(self, httpx_mock, key, monkeypatch):
        """httpx times each phase separately, so a slow server is cut off by the overall deadline instead."""
        monkeypatch.setattr(commcarehq_api, "HQ_REQUEST_TIMEOUT", 0.1)

        async def stall(request):
            await asyncio.sleep(5)

        self._mock(httpx_mock, key, "app1", json={})
        httpx_mock.add_callback(stall, url=APP_URL.format(url=key.hq_server.url, app_id="app2"))
        ok, error = check_api_key_access(key, [app_path("dom", "app1"), app_path("dom", "app2")])
        assert ok is None  # the check that finished keeps its result
        assert error is not None
        assert not isinstance(error, CommCareHQAccessDenied)


@pytest.mark.django_db
@pytest.mark.usefixtures("httpx_mock")
def test_app_structure_fetch_with_a_malformed_server_url_raises_hq_exception():
    """httpx raises InvalidURL outside RequestError, so the fetch must turn it into an HQ error, not a 500.

    Unlike the async access check, the sync fetch doesn't reject an out-of-range port: getaddrinfo wraps it
    (99999 becomes 34463) and httpx really connects, so that case isn't tested here. `httpx_mock` keeps any
    request from reaching the network."""
    key = HQApiKeyFactory()
    key.hq_server.url = "http://[::1"
    with pytest.raises(CommCareHQAPIException):
        get_app_structure(key, SimpleNamespace(cc_domain="dom", cc_app_id="app1"))


@pytest.mark.django_db
class TestListCalls:
    """The domain and app lists feed the opportunity setup selects, so every failure must raise
    CommCareHQAPIException for the view to turn into a message."""

    @pytest.fixture
    def key(self):
        return HQApiKeyFactory()

    @pytest.fixture(params=["domains", "applications"])
    def fetch(self, request, key):
        if request.param == "domains":
            return lambda **kwargs: get_domains_for_user(key, **kwargs)
        return lambda **kwargs: get_applications_for_user_by_domain(key, "dom", **kwargs)

    @pytest.mark.parametrize("status, access_denied", [(401, True), (403, True), (500, False), (504, False)])
    def test_only_refusals_are_access_denied(self, httpx_mock, fetch, status, access_denied):
        httpx_mock.add_response(status_code=status)
        with pytest.raises(CommCareHQAPIException) as exc_info:
            fetch()
        assert isinstance(exc_info.value, CommCareHQAccessDenied) is access_denied

    @pytest.mark.parametrize(
        "fetch_list, access_denied",
        [
            # The domain list names no domain, so its 404 means a wrong server URL.
            (lambda key: get_domains_for_user(key), False),
            (lambda key: get_applications_for_user_by_domain(key, "dom"), True),
        ],
    )
    def test_404_is_access_denied_only_for_a_domain(self, httpx_mock, key, fetch_list, access_denied):
        httpx_mock.add_response(status_code=404)
        with pytest.raises(CommCareHQAPIException) as exc_info:
            fetch_list(key)
        assert isinstance(exc_info.value, CommCareHQAccessDenied) is access_denied

    def test_transport_error_raises_hq_exception(self, httpx_mock, fetch):
        httpx_mock.add_exception(httpx.ReadTimeout("timed out"))
        _assert_hq_failure(fetch)

    def test_a_key_with_a_non_ascii_character_raises_hq_exception(self, key, fetch):
        key.api_key = "secret\u200b"
        _assert_hq_failure(fetch)

    def test_call_that_outlasts_the_deadline_raises_hq_exception(self, httpx_mock, fetch):

        async def stall(request):
            await asyncio.sleep(5)

        httpx_mock.add_callback(stall)
        with pytest.raises(CommCareHQAPIException, match="no answer within 0.1s"):
            fetch(timeout=0.1)

    @pytest.mark.parametrize(
        "response",
        [
            {"text": "<html>Down for maintenance</html>"},
            {"json": {"meta": {}}},
            {"json": {"objects": "nope"}},
            {"json": ["not", "a", "dict"]},
            {"json": {"objects": ["not a dict"]}},
        ],
    )
    def test_answer_that_is_not_hqs_list_raises_hq_exception(self, httpx_mock, fetch, response):
        """A proxy or maintenance page can answer 200 with something else entirely."""
        httpx_mock.add_response(**response)
        _assert_hq_failure(fetch)

    def test_error_body_is_truncated(self, httpx_mock, fetch):
        httpx_mock.add_response(status_code=500, text="x" * 10_000)
        with pytest.raises(CommCareHQAPIException) as exc_info:
            fetch()
        assert len(str(exc_info.value)) < 1_000

    def test_lists_domains(self, httpx_mock, key):
        httpx_mock.add_response(json={"objects": [{"domain_name": "dom"}]})
        assert get_domains_for_user(key) == ["dom"]

    def test_asks_hq_for_its_light_app_list(self, httpx_mock, key):
        httpx_mock.add_response(json={"objects": []})
        get_applications_for_user_by_domain(key, "dom")
        url = httpx_mock.get_request().url
        assert url.path.endswith("/a/dom/api/v0.5/application/")
        assert url.params["light_mode"] == "true"

    @pytest.mark.parametrize(
        "objects",
        [
            pytest.param(
                [
                    {"id": "a1", "name": "App", "has_released_build": True},
                    {"id": "a2", "name": "", "has_released_build": False},
                ],
                id="light list",
            ),
            pytest.param(
                [
                    {"id": "a1", "name": "App", "versions": [{"is_released": False}, {"is_released": True}]},
                    {"id": "a2", "versions": [{"is_released": False}]},
                ],
                id="full list from an HQ server without light mode",
            ),
        ],
    )
    def test_lists_apps(self, httpx_mock, key, objects):
        httpx_mock.add_response(json={"objects": objects})
        assert get_applications_for_user_by_domain(key, "dom") == [
            {"id": "a1", "name": "App", "is_released": True},
            {"id": "a2", "name": "a2", "is_released": False},
        ]


def _assert_hq_failure(fetch):
    """`fetch` raises CommCareHQAPIException for HQ failing, not CommCareHQAccessDenied for a refused key."""
    with pytest.raises(CommCareHQAPIException) as exc_info:
        fetch()
    assert not isinstance(exc_info.value, CommCareHQAccessDenied)


@pytest.mark.parametrize(
    "domain, expected",
    [
        ("my-project", True),
        ("legacy_project.v2:test", True),
        ("..", False),
        ("../other", False),
        ("x?limit=1", False),
        ("x y", False),
        ("x\ny", False),
        ("projet-é", False),
    ],
)
def test_is_valid_hq_domain_name(domain, expected):
    assert is_valid_hq_domain_name(domain) is expected
