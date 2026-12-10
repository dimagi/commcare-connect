import datetime
from unittest.mock import patch

import httpx
import pytest

from commcare_connect.commcarehq.tests.factories import HQServerFactory
from commcare_connect.flags.flag_names import LEARN_LESS_OPPORTUNITIES
from commcare_connect.flags.tests.factories import FlagFactory
from commcare_connect.opportunity.app_xml import DeliverUnit as DeliverUnitData
from commcare_connect.opportunity.app_xml import Module
from commcare_connect.opportunity.forms import API_KEY_CANNOT_CREATE_MOBILE_WORKERS
from commcare_connect.opportunity.models import CommCareApp, HQApiKey, Opportunity
from commcare_connect.opportunity.tests.factories import DeliveryTypeFactory, HQApiKeyFactory
from commcare_connect.program.models import Program, ProgramApplication, ProgramApplicationStatus
from commcare_connect.program.tests.factories import ProgramApplicationFactory, ProgramFactory
from commcare_connect.utils.commcarehq_api import CommCareHQAccessDenied, CommCareHQAPIException

# The managed opportunity create asks HQ whether the key can create mobile workers.
pytestmark = pytest.mark.usefixtures("hq_grants_app_access")


@pytest.fixture
def delivery_type(db):
    return DeliveryTypeFactory(slug="test-delivery")


@pytest.fixture
def hq_server(db):
    return HQServerFactory()


@pytest.fixture
def hq_api_key(program_manager_org_user_admin, hq_server):
    return HQApiKeyFactory(user=program_manager_org_user_admin, hq_server=hq_server)


@pytest.fixture
def program(program_manager_org, delivery_type):
    return ProgramFactory(
        organization=program_manager_org,
        start_date=datetime.date(2026, 1, 1),
        end_date=datetime.date(2026, 12, 31),
        budget=500000,
    )


@pytest.fixture
def accepted_application(program, organization):
    return ProgramApplicationFactory(
        program=program,
        organization=organization,
        status=ProgramApplicationStatus.ACCEPTED,
    )


@pytest.fixture
def mock_hq_apps(monkeypatch):
    """Mock get_applications_for_user_by_domain to return both test app IDs."""

    def fake_get_apps(api_key, domain):
        return [
            {"id": "learn-app-123", "name": "Test Learn App"},
            {"id": "deliver-app-456", "name": "Test Deliver App"},
            {"id": "learn-e2e", "name": "E2E Learn App"},
            {"id": "deliver-e2e", "name": "E2E Deliver App"},
        ]

    monkeypatch.setattr(
        "commcare_connect.program.api.serializers.get_applications_for_user_by_domain",
        fake_get_apps,
    )


@pytest.mark.django_db
class TestPermissions:
    def test_unauthenticated_user_rejected(self, api_client):
        response = api_client.post("/api/programs/", {})
        assert response.status_code == 401

    def test_non_admin_user_rejected(self, api_client, program_manager_org, program_manager_org_user_member):
        api_client.force_authenticate(program_manager_org_user_member)
        response = api_client.post("/api/programs/", {"organization": program_manager_org.slug}, format="json")
        assert response.status_code == 403

    def test_non_program_manager_org_rejected(self, api_client, organization, org_user_admin, delivery_type):
        api_client.force_authenticate(org_user_admin)
        response = api_client.post(
            "/api/programs/",
            {
                "organization": organization.slug,
                "name": "Test",
                "description": "Test",
                "delivery_type": delivery_type.slug,
                "budget": 1000,
                "currency": "USD",
                "country": "United States of America",
                "start_date": "2026-05-01",
                "end_date": "2026-12-31",
            },
            format="json",
        )
        assert response.status_code == 403


def _program_payload(org, delivery_type):
    return {
        "name": "Test Program",
        "description": "A test program",
        "organization": org.slug,
        "delivery_type": delivery_type.slug,
        "budget": 500000,
        "currency": "USD",
        "country": "United States of America",
        "start_date": "2026-05-01",
        "end_date": "2026-12-31",
    }


@pytest.mark.django_db
class TestProgramCreate:
    def test_create_program_success(
        self, api_client, program_manager_org, program_manager_org_user_admin, delivery_type
    ):
        api_client.force_authenticate(program_manager_org_user_admin)
        response = api_client.post(
            "/api/programs/",
            _program_payload(program_manager_org, delivery_type),
            format="json",
        )
        assert response.status_code == 201
        assert response.data["name"] == "Test Program"
        assert response.data["program_id"] is not None
        assert response.data["organization"] == program_manager_org.slug
        assert Program.objects.filter(name="Test Program").exists()

    def test_create_program_end_before_start(
        self, api_client, program_manager_org, program_manager_org_user_admin, delivery_type
    ):
        api_client.force_authenticate(program_manager_org_user_admin)
        payload = _program_payload(program_manager_org, delivery_type)
        payload["start_date"] = "2026-12-31"
        payload["end_date"] = "2026-05-01"
        response = api_client.post("/api/programs/", payload, format="json")
        assert response.status_code == 400

    def test_create_program_nonexistent_org(self, api_client, user):
        api_client.force_authenticate(user)
        response = api_client.post(
            "/api/programs/",
            {
                "name": "Test",
                "description": "Test",
                "organization": "nonexistent",
                "delivery_type": "test",
                "budget": 1000,
                "currency": "USD",
                "country": "United States of America",
                "start_date": "2026-05-01",
                "end_date": "2026-12-31",
            },
            format="json",
        )
        assert response.status_code == 403


@pytest.mark.django_db
class TestProgramApplication:
    @patch("commcare_connect.program.api.views.send_program_invite_email")
    def test_invite_organization(
        self,
        mock_send_email,
        api_client,
        program_manager_org_user_admin,
        program,
        organization,
        django_capture_on_commit_callbacks,
    ):
        api_client.force_authenticate(program_manager_org_user_admin)
        with django_capture_on_commit_callbacks(execute=True):
            response = api_client.post(
                f"/api/programs/{program.program_id}/applications/",
                {"organization": organization.slug},
                format="json",
            )
        assert response.status_code == 201
        assert response.data["status"] == "invited"
        assert response.data["organization"] == organization.slug
        application = ProgramApplication.objects.get(program=program, organization=organization)
        mock_send_email.assert_called_once_with(application.id)

    @pytest.mark.parametrize(
        "initial_status,expected_status_code",
        [
            pytest.param(ProgramApplicationStatus.INVITED, 200, id="invited"),
            pytest.param(ProgramApplicationStatus.ACCEPTED, 400, id="already_accepted"),
        ],
    )
    def test_accept_application(
        self, api_client, program_manager_org_user_admin, program, initial_status, expected_status_code
    ):
        application = ProgramApplicationFactory(program=program, status=initial_status)
        api_client.force_authenticate(program_manager_org_user_admin)
        response = api_client.post(
            f"/api/programs/{program.program_id}/applications/{application.program_application_id}/accept/",
        )
        assert response.status_code == expected_status_code
        application.refresh_from_db()
        assert application.status == ProgramApplicationStatus.ACCEPTED

    def test_invite_requires_program_org_admin(self, api_client, user, program, organization):
        api_client.force_authenticate(user)
        response = api_client.post(
            f"/api/programs/{program.program_id}/applications/",
            {"organization": organization.slug},
            format="json",
        )
        assert response.status_code == 403


def _opportunity_payload(org, hq_server, hq_api_key):
    return {
        "name": "Test Opportunity",
        "description": "A test opportunity",
        "short_description": "Short desc",
        "organization": org.slug,
        "start_date": "2026-05-01",
        "end_date": "2026-12-31",
        "total_budget": 100000,
        "learn_app": {
            "hq_server_url": hq_server.url,
            "api_key": hq_api_key.api_key,
            "cc_domain": "test-domain",
            "cc_app_id": "learn-app-123",
            "description": "Learn app desc",
            "passing_score": 80,
        },
        "deliver_app": {
            "hq_server_url": hq_server.url,
            "api_key": hq_api_key.api_key,
            "cc_domain": "test-domain",
            "cc_app_id": "deliver-app-456",
        },
    }


@pytest.mark.django_db
class TestProgramOpportunityCreate:
    @patch("commcare_connect.program.api.views.send_opportunity_created_email")
    @patch("commcare_connect.opportunity.tasks.get_connect_blocks_for_app")
    @patch("commcare_connect.opportunity.tasks.get_deliver_units_for_app")
    def test_create_opportunity(
        self,
        mock_deliver_units,
        mock_learn_modules,
        mock_send_email,
        mock_hq_apps,
        api_client,
        program_manager_org_user_admin,
        program,
        organization,
        accepted_application,
        hq_server,
        hq_api_key,
        django_capture_on_commit_callbacks,
    ):
        mock_learn_modules.return_value = [Module(id="mod-1", name="Module 1", description="Desc", time_estimate=10)]
        mock_deliver_units.return_value = [
            DeliverUnitData(id="du-1", name="Deliver Unit 1"),
            DeliverUnitData(id="du-2", name="Deliver Unit 2"),
        ]

        api_client.force_authenticate(program_manager_org_user_admin)
        with django_capture_on_commit_callbacks(execute=True):
            response = api_client.post(
                f"/api/programs/{program.program_id}/opportunities/",
                _opportunity_payload(organization, hq_server, hq_api_key),
                format="json",
            )
        assert response.status_code == 201
        assert response.data["managed"] is True
        assert response.data["program_id"] == str(program.program_id)
        assert response.data["organization"] == organization.slug
        assert response.data["start_date"] == "2026-05-01"
        assert response.data["end_date"] == "2026-12-31"
        assert response.data["total_budget"] == 100000
        assert response.data["active"] is False
        assert len(response.data["learn_app"]["learn_modules"]) == 1
        assert response.data["learn_app"]["learn_modules"][0]["time_estimate_minutes"] == 600
        assert len(response.data["deliver_app"]["deliver_units"]) == 2

        opp = Opportunity.objects.get(opportunity_id=response.data["opportunity_id"])
        assert opp.organization == organization
        assert opp.program == program
        assert opp.currency == program.currency
        assert opp.delivery_type == program.delivery_type
        assert opp.learn_app.name == "Test Learn App"
        assert opp.deliver_app.name == "Test Deliver App"
        # is_test defaults to True when not supplied
        assert response.data["is_test"] is True
        assert opp.is_test is True
        mock_send_email.assert_called_once_with(opp.id)

    @patch("commcare_connect.opportunity.tasks.get_connect_blocks_for_app")
    @patch("commcare_connect.opportunity.tasks.get_deliver_units_for_app")
    def test_create_opportunity_same_learn_deliver_app_fails(
        self,
        mock_deliver_units,
        mock_learn_modules,
        mock_hq_apps,
        api_client,
        program_manager_org_user_admin,
        program,
        organization,
        accepted_application,
        hq_server,
        hq_api_key,
    ):
        api_client.force_authenticate(program_manager_org_user_admin)
        payload = _opportunity_payload(organization, hq_server, hq_api_key)
        payload["deliver_app"]["cc_app_id"] = payload["learn_app"]["cc_app_id"]
        response = api_client.post(
            f"/api/programs/{program.program_id}/opportunities/",
            payload,
            format="json",
        )
        assert response.status_code == 400

    @patch("commcare_connect.opportunity.tasks.get_connect_blocks_for_app")
    @patch("commcare_connect.opportunity.tasks.get_deliver_units_for_app")
    def test_create_opportunity_unaccepted_org_fails(
        self,
        mock_deliver_units,
        mock_learn_modules,
        mock_hq_apps,
        api_client,
        program_manager_org_user_admin,
        program,
        organization,
        accepted_application,
        hq_server,
        hq_api_key,
    ):
        ProgramApplication.objects.filter(program=program).update(status=ProgramApplicationStatus.INVITED)
        api_client.force_authenticate(program_manager_org_user_admin)
        response = api_client.post(
            f"/api/programs/{program.program_id}/opportunities/",
            _opportunity_payload(organization, hq_server, hq_api_key),
            format="json",
        )
        assert response.status_code == 400

    @patch("commcare_connect.opportunity.tasks.get_connect_blocks_for_app")
    @patch("commcare_connect.opportunity.tasks.get_deliver_units_for_app")
    def test_create_opportunity_dates_outside_program_fails(
        self,
        mock_deliver_units,
        mock_learn_modules,
        mock_hq_apps,
        api_client,
        program_manager_org_user_admin,
        program,
        organization,
        accepted_application,
        hq_server,
        hq_api_key,
    ):
        api_client.force_authenticate(program_manager_org_user_admin)
        payload = _opportunity_payload(organization, hq_server, hq_api_key)
        payload["start_date"] = "2020-01-01"
        response = api_client.post(
            f"/api/programs/{program.program_id}/opportunities/",
            payload,
            format="json",
        )
        assert response.status_code == 400

    @patch("commcare_connect.opportunity.tasks.get_connect_blocks_for_app")
    @patch("commcare_connect.opportunity.tasks.get_deliver_units_for_app")
    def test_create_opportunity_budget_exceeds_program_fails(
        self,
        mock_deliver_units,
        mock_learn_modules,
        mock_hq_apps,
        api_client,
        program_manager_org_user_admin,
        program,
        organization,
        accepted_application,
        hq_server,
        hq_api_key,
    ):
        api_client.force_authenticate(program_manager_org_user_admin)
        payload = _opportunity_payload(organization, hq_server, hq_api_key)
        payload["total_budget"] = 999999999
        response = api_client.post(
            f"/api/programs/{program.program_id}/opportunities/",
            payload,
            format="json",
        )
        assert response.status_code == 400

    @patch("commcare_connect.opportunity.tasks.get_connect_blocks_for_app")
    @patch("commcare_connect.opportunity.tasks.get_deliver_units_for_app")
    def test_create_opportunity_registers_new_api_key(
        self,
        mock_deliver_units,
        mock_learn_modules,
        mock_hq_apps,
        api_client,
        program_manager_org_user_admin,
        program,
        organization,
        accepted_application,
        hq_server,
    ):
        """If the caller supplies an api_key string that doesn't exist yet, it gets created for them."""
        mock_learn_modules.return_value = []
        mock_deliver_units.return_value = [DeliverUnitData(id="du-1", name="DU 1")]

        # Note: no hq_api_key fixture used — we're supplying a fresh key string
        fresh_key = "freshly-minted-api-key-12345"
        assert not HQApiKey.objects.filter(api_key=fresh_key).exists()

        api_client.force_authenticate(program_manager_org_user_admin)
        payload = _opportunity_payload(organization, hq_server, type("K", (), {"api_key": fresh_key})())
        response = api_client.post(
            f"/api/programs/{program.program_id}/opportunities/",
            payload,
            format="json",
        )
        assert response.status_code == 201
        key = HQApiKey.objects.get(api_key=fresh_key)
        assert key.user == program_manager_org_user_admin
        assert key.hq_server == hq_server

    @patch("commcare_connect.program.api.serializers.get_applications_for_user_by_domain")
    @patch("commcare_connect.opportunity.tasks.get_connect_blocks_for_app")
    @patch("commcare_connect.opportunity.tasks.get_deliver_units_for_app")
    def test_create_opportunity_app_not_found_in_hq(
        self,
        mock_deliver_units,
        mock_learn_modules,
        mock_hq_apps,
        api_client,
        program_manager_org_user_admin,
        program,
        organization,
        accepted_application,
        hq_server,
        hq_api_key,
    ):
        # Return apps list that doesn't include our cc_app_ids
        mock_hq_apps.return_value = [{"id": "some-other-app", "name": "Other"}]
        api_client.force_authenticate(program_manager_org_user_admin)
        response = api_client.post(
            f"/api/programs/{program.program_id}/opportunities/",
            _opportunity_payload(organization, hq_server, hq_api_key),
            format="json",
        )
        assert response.status_code == 400

    @patch("commcare_connect.program.api.views.send_opportunity_created_email")
    @patch("commcare_connect.program.api.serializers.get_applications_for_user_by_domain")
    @patch("commcare_connect.opportunity.tasks.get_connect_blocks_for_app")
    @patch("commcare_connect.opportunity.tasks.get_deliver_units_for_app")
    def test_create_opportunity_rolls_back_when_hq_sync_fails(
        self,
        mock_deliver_units,
        mock_learn_modules,
        mock_hq_apps,
        mock_send_email,
        api_client,
        program_manager_org_user_admin,
        program,
        organization,
        accepted_application,
        hq_server,
        hq_api_key,
        django_capture_on_commit_callbacks,
    ):
        """If the HQ sync step fails, the opportunity + apps should be rolled back and no email sent."""
        mock_hq_apps.return_value = [
            {"id": "learn-app-123", "name": "Test Learn App"},
            {"id": "deliver-app-456", "name": "Test Deliver App"},
        ]
        # Name lookup succeeds, but the sync step fails with a network error
        mock_learn_modules.side_effect = httpx.ConnectError("connection refused")

        api_client.force_authenticate(program_manager_org_user_admin)
        with django_capture_on_commit_callbacks(execute=True):
            response = api_client.post(
                f"/api/programs/{program.program_id}/opportunities/",
                _opportunity_payload(organization, hq_server, hq_api_key),
                format="json",
            )
        assert response.status_code == 502
        assert not Opportunity.objects.filter(program=program).exists()
        assert not CommCareApp.objects.filter(cc_app_id="learn-app-123").exists()
        assert not CommCareApp.objects.filter(cc_app_id="deliver-app-456").exists()
        mock_send_email.assert_not_called()


@pytest.mark.django_db
class TestManagedOpportunityCreateMobileWorkerCheck:
    @pytest.fixture
    def post_opportunity(
        self,
        mock_hq_apps,
        api_client,
        program_manager_org_user_admin,
        program,
        organization,
        accepted_application,
        hq_server,
        hq_api_key,
    ):
        """Post the standard payload as the program admin, with `app_changes` merged into its learn and deliver
        apps."""

        def post(**app_changes):
            payload = _opportunity_payload(organization, hq_server, hq_api_key)
            for app_name, changes in app_changes.items():
                payload[app_name].update(changes)
            api_client.force_authenticate(program_manager_org_user_admin)
            return api_client.post(f"/api/programs/{program.program_id}/opportunities/", payload, format="json")

        return post

    @pytest.fixture
    def hq_answers(self, monkeypatch):
        """Record the mobile worker checks, answering each domain from `answers` (None means allowed)."""
        answers, checked = {}, []

        def fake(api_key, paths):
            checked.extend((api_key, path) for path in paths)
            return [answers.get(path.split("/")[2]) for path in paths]

        monkeypatch.setattr("commcare_connect.program.api.serializers.check_api_key_access", fake)
        return answers, checked

    def test_refuses_key_that_cannot_create_mobile_workers(self, post_opportunity, hq_answers, hq_api_key, program):
        answers, checked = hq_answers
        answers["deliver-domain"] = CommCareHQAccessDenied("403")

        response = post_opportunity(deliver_app={"cc_domain": "deliver-domain"})

        assert response.status_code == 400
        assert not Opportunity.objects.filter(program=program).exists()
        assert response.json()["learn_app"]["api_key"] == [
            API_KEY_CANNOT_CREATE_MOBILE_WORKERS.format(domain="deliver-domain")
        ]
        # The learn key is the one the opportunity keeps, so it is checked in both domains.
        assert checked == [
            (hq_api_key, "/a/deliver-domain/api/v0.5/user/?limit=1"),
            (hq_api_key, "/a/test-domain/api/v0.5/user/?limit=1"),
        ]

    def test_refuses_to_create_when_hq_cannot_answer(self, post_opportunity, hq_answers):
        answers, _checked = hq_answers
        answers["test-domain"] = CommCareHQAPIException("503")

        response = post_opportunity()

        assert (response.status_code, response.json()) == (
            400,
            {"non_field_errors": ["Could not reach CommCare HQ to check the API key."]},
        )

    @pytest.mark.parametrize("app", ["learn_app", "deliver_app"])
    def test_rejects_domain_that_is_not_a_project_space(self, post_opportunity, hq_answers, app):
        response = post_opportunity(**{app: {"cc_domain": "../../a/other-domain/api/v0.5/web-user/?"}})

        assert response.status_code == 400
        assert response.json()[app]["cc_domain"] == ["Enter an HQ project space name."]
        assert hq_answers[1] == []


@pytest.mark.django_db
class TestLearnLessOpportunityCreate:
    @pytest.fixture
    def learn_less_flag(self, clear_flag_cache, program):
        flag = FlagFactory(name=LEARN_LESS_OPPORTUNITIES, everyone=None)
        flag.organizations.add(program.organization)
        return flag

    @pytest.fixture
    def deliver_server(self, db):
        return HQServerFactory()

    @pytest.fixture
    def post_without_learn_app(
        self,
        mock_hq_apps,
        api_client,
        program_manager_org_user_admin,
        program,
        organization,
        accepted_application,
        hq_server,
        hq_api_key,
        deliver_server,
    ):
        """Post the standard payload with its Learn app left out ("missing") or null, and a Deliver app on its own
        HQ server and key."""

        def post(learn_app="missing"):
            payload = _opportunity_payload(organization, hq_server, hq_api_key)
            payload["deliver_app"].update(hq_server_url=deliver_server.url, api_key="deliver-key")
            if learn_app == "missing":
                del payload["learn_app"]
            else:
                payload["learn_app"] = learn_app
            api_client.force_authenticate(program_manager_org_user_admin)
            return api_client.post(f"/api/programs/{program.program_id}/opportunities/", payload, format="json")

        return post

    @pytest.mark.parametrize(
        "learn_app, error",
        [("missing", "This field is required."), (None, "This field may not be null.")],
    )
    def test_refused_when_flag_is_off(self, post_without_learn_app, program, clear_flag_cache, learn_app, error):
        response = post_without_learn_app(learn_app)

        assert (response.status_code, response.json()) == (400, {"learn_app": [error]})
        assert not Opportunity.objects.filter(program=program).exists()

    @pytest.mark.parametrize("learn_app", ["missing", None])
    @patch("commcare_connect.program.api.views.send_opportunity_created_email")
    @patch("commcare_connect.opportunity.tasks.get_connect_blocks_for_app")
    @patch("commcare_connect.opportunity.tasks.get_deliver_units_for_app")
    def test_creates_learn_less_opportunity_when_flag_is_on(
        self,
        mock_deliver_units,
        mock_learn_modules,
        mock_send_email,
        post_without_learn_app,
        learn_less_flag,
        deliver_server,
        learn_app,
    ):
        mock_deliver_units.return_value = [DeliverUnitData(id="du-1", name="Deliver Unit 1")]

        response = post_without_learn_app(learn_app)

        assert response.status_code == 201
        assert response.data["learn_app"] is None
        assert len(response.data["deliver_app"]["deliver_units"]) == 1
        mock_learn_modules.assert_not_called()
        opp = Opportunity.objects.get(opportunity_id=response.data["opportunity_id"])
        assert opp.learn_app is None
        assert opp.deliver_app.name == "Test Deliver App"
        # With no Learn app, the opportunity keeps the Deliver app's key and server.
        assert opp.api_key.api_key == "deliver-key"
        assert opp.hq_server == deliver_server

    def test_checks_the_deliver_key_for_mobile_workers(self, post_without_learn_app, learn_less_flag, monkeypatch):
        checked = []

        def refuse(api_key, paths):
            checked.extend((api_key.api_key, path) for path in paths)
            return [CommCareHQAccessDenied("403") for _path in paths]

        monkeypatch.setattr("commcare_connect.program.api.serializers.check_api_key_access", refuse)

        response = post_without_learn_app()

        assert response.status_code == 400
        assert response.json() == {
            "deliver_app": {"api_key": [API_KEY_CANNOT_CREATE_MOBILE_WORKERS.format(domain="test-domain")]}
        }
        assert checked == [("deliver-key", "/a/test-domain/api/v0.5/user/?limit=1")]
