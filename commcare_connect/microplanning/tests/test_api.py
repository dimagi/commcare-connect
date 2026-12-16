import pytest
from django.urls import reverse

from commcare_connect.flags.flag_names import MICROPLANNING
from commcare_connect.flags.models import Flag
from commcare_connect.utils.tests.api import add_token_credentials

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("clear_flag_cache")]


def _url(opportunity):
    return reverse("api:microplanning_enablement", kwargs={"opportunity_id": opportunity.opportunity_id})


def _put(client, opportunity, body):
    return client.put(_url(opportunity), body, format="json")


@pytest.fixture
def microplanning_flag():
    return Flag.objects.create(name=MICROPLANNING)


@pytest.fixture
def pm_client(api_client, program_manager_org_user_admin):
    add_token_credentials(api_client, program_manager_org_user_admin)
    return api_client


@pytest.mark.usefixtures("microplanning_flag")
class TestMicroplanningEnablementView:
    def test_turns_on_and_off(self, pm_client, pm_opportunity):
        assert pm_client.get(_url(pm_opportunity)).json() == {"enabled": False}

        response = _put(pm_client, pm_opportunity, {"enabled": True})
        assert (response.status_code, response.json()) == (200, {"enabled": True})
        assert pm_client.get(_url(pm_opportunity)).json() == {"enabled": True}

        response = _put(pm_client, pm_opportunity, {"enabled": False})
        assert (response.status_code, response.json()) == (200, {"enabled": False})

    def test_off_answers_on_when_the_program_has_it(self, pm_client, pm_opportunity, microplanning_flag):
        microplanning_flag.programs.add(pm_opportunity.program)
        assert _put(pm_client, pm_opportunity, {"enabled": False}).json() == {"enabled": True}

    @pytest.mark.parametrize("caller", ["org_user_admin", "program_manager_org_user_member"])
    def test_only_managing_org_admins(self, request, api_client, pm_opportunity, microplanning_flag, caller):
        add_token_credentials(api_client, request.getfixturevalue(caller))
        assert api_client.get(_url(pm_opportunity)).status_code == 404
        assert _put(api_client, pm_opportunity, {"enabled": True}).status_code == 404
        assert not microplanning_flag.opportunities.exists()

    def test_signed_in_session_works(self, api_client, pm_opportunity, program_manager_org_user_admin):
        api_client.force_login(program_manager_org_user_admin)
        assert _put(api_client, pm_opportunity, {"enabled": True}).json() == {"enabled": True}

    @pytest.mark.parametrize(
        "body",
        [
            {},
            {"enabled": None},
            # DRF's BooleanField would read these as booleans.
            {"enabled": "true"},
            {"enabled": "off"},
            {"enabled": 1},
            {"enabled": 0},
        ],
    )
    def test_bad_body_is_400(self, pm_client, pm_opportunity, body):
        assert _put(pm_client, pm_opportunity, body).status_code == 400

    @pytest.mark.parametrize("content_type", ["application/x-www-form-urlencoded", "multipart/form-data; boundary=x"])
    def test_empty_form_body_is_400(self, pm_client, pm_opportunity, content_type):
        # DRF skips the parser for an empty body, and would read the missing `enabled` as false.
        _put(pm_client, pm_opportunity, {"enabled": True})
        response = pm_client.generic("PUT", _url(pm_opportunity), "", content_type=content_type)
        assert response.status_code == 400
        assert pm_client.get(_url(pm_opportunity)).json() == {"enabled": True}

    def test_form_body_is_415(self, pm_client, pm_opportunity):
        # A form without `enabled` would otherwise read as false.
        assert pm_client.put(_url(pm_opportunity), {}, format="multipart").status_code == 415

    def test_put_needs_write_scope(self, api_client, pm_opportunity, program_manager_org_user_admin):
        add_token_credentials(api_client, program_manager_org_user_admin, scope="read")
        assert api_client.get(_url(pm_opportunity)).status_code == 200
        assert _put(api_client, pm_opportunity, {"enabled": True}).status_code == 403


class TestMicroplanningEnablementWithoutTheFlag:
    def test_turning_on_is_400(self, pm_client, pm_opportunity):
        response = _put(pm_client, pm_opportunity, {"enabled": True})
        assert response.status_code == 400
        assert not Flag.objects.filter(name=MICROPLANNING).exists()

    def test_turning_off_and_reading_work(self, pm_client, pm_opportunity):
        assert pm_client.get(_url(pm_opportunity)).json() == {"enabled": False}
        assert _put(pm_client, pm_opportunity, {"enabled": False}).json() == {"enabled": False}
