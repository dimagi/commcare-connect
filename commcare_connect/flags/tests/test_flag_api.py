from unittest.mock import patch

import pytest

from commcare_connect.data_export.tests.helpers import add_export_credentials, add_export_only_credentials
from commcare_connect.flags.flag_names import MICROPLANNING
from commcare_connect.flags.models import Flag
from commcare_connect.flags.tests.factories import FlagFactory

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("clear_flag_cache")]


def _url(opportunity, flag_name=MICROPLANNING):
    return f"/api/flags/{flag_name}/opportunities/{opportunity.opportunity_id}/"


def _put(api_client, url, enabled=True):
    return api_client.put(url, {"enabled": enabled}, format="json")


class TestToggle:
    def test_managing_org_admin_enables_and_disables(self, api_client, program_manager_org_user_admin, pm_opportunity):
        api_client.force_authenticate(program_manager_org_user_admin)
        url = _url(pm_opportunity)
        assert _put(api_client, url).data == {"enabled": True}
        response = _put(api_client, url)
        assert response.status_code == 200
        assert api_client.get(url).data["enabled"] is True
        response = _put(api_client, url, enabled=False)
        assert response.status_code == 200
        assert response.data == {"enabled": False}
        assert _put(api_client, url, enabled=False).status_code == 200

    def test_disable_answers_on_when_organization_has_flag(
        self, api_client, program_manager_org_user_admin, pm_opportunity
    ):
        FlagFactory(name=MICROPLANNING).organizations.add(pm_opportunity.organization)
        api_client.force_authenticate(program_manager_org_user_admin)
        url = _url(pm_opportunity)
        assert api_client.get(url).data == {"enabled": True}
        assert _put(api_client, url, enabled=False).data == {"enabled": True}

    def test_managing_org_admin_cannot_toggle_other_flags(
        self, api_client, program_manager_org_user_admin, pm_opportunity
    ):
        flag = FlagFactory(name="session_tracking")
        api_client.force_authenticate(program_manager_org_user_admin)
        assert _put(api_client, _url(pm_opportunity, "session_tracking")).status_code == 404
        assert not flag.opportunities.exists()

    @pytest.mark.parametrize("who", ["org_user_admin", "program_manager_org_user_member", "user"])
    def test_others_get_404(self, request, api_client, pm_opportunity, who):
        api_client.force_authenticate(request.getfixturevalue(who))
        assert _put(api_client, _url(pm_opportunity)).status_code == 404
        assert not Flag.objects.filter(name=MICROPLANNING).exists()

    def test_staff_toggles_any_flag(self, api_client, staff_user, pm_opportunity):
        flag = FlagFactory(name="session_tracking")
        api_client.force_authenticate(staff_user)
        url = _url(pm_opportunity, "session_tracking")
        assert _put(api_client, url).data["enabled"] is True
        assert list(flag.opportunities.all()) == [pm_opportunity]
        assert _put(api_client, url, enabled=False).data["enabled"] is False
        assert not flag.opportunities.exists()

    @pytest.mark.parametrize("path", ["programs/{program_id}", "organizations/{slug}"])
    def test_no_program_or_org_endpoints(self, api_client, staff_user, pm_opportunity, path):
        api_client.force_authenticate(staff_user)
        target = path.format(program_id=pm_opportunity.program.program_id, slug=pm_opportunity.organization.slug)
        assert _put(api_client, f"/api/flags/{MICROPLANNING}/{target}/").status_code == 404

    @pytest.mark.parametrize("method", ["get", "put"])
    def test_staff_unknown_flag_is_404_and_not_a_refusal(self, api_client, staff_user, pm_opportunity, method):
        api_client.force_authenticate(staff_user)
        url = _url(pm_opportunity, "nope")
        with patch("commcare_connect.flags.api.views.log_denied_as_not_found") as log_denied:
            response = api_client.get(url) if method == "get" else _put(api_client, url)
            assert response.status_code == 404
        log_denied.assert_not_called()
        assert not Flag.objects.filter(name="nope").exists()

    @pytest.mark.parametrize("who", ["staff_user", "program_manager_org_user_admin"])
    def test_unknown_opportunity_is_404_and_not_a_refusal(self, request, api_client, who):
        api_client.force_authenticate(request.getfixturevalue(who))
        url = "/api/flags/microplanning/opportunities/00000000-0000-0000-0000-000000000000/"
        with patch("commcare_connect.flags.api.views.log_denied_as_not_found") as log_denied:
            assert _put(api_client, url).status_code == 404
        log_denied.assert_not_called()

    def test_refusal_is_logged(self, api_client, org_user_admin, pm_opportunity):
        api_client.force_authenticate(org_user_admin)
        with patch("commcare_connect.flags.api.views.log_denied_as_not_found") as log_denied:
            assert _put(api_client, _url(pm_opportunity)).status_code == 404
        log_denied.assert_called_once()

    def test_malformed_uuid_is_404(self, api_client, staff_user):
        api_client.force_authenticate(staff_user)
        assert _put(api_client, "/api/flags/microplanning/opportunities/not-a-uuid/").status_code == 404

    def test_write_scope_required(self, api_client, program_manager_org_user_admin, pm_opportunity):
        url = _url(pm_opportunity)
        add_export_only_credentials(api_client, program_manager_org_user_admin)
        assert _put(api_client, url).status_code == 403
        assert api_client.get(url).status_code == 200
        add_export_credentials(api_client, program_manager_org_user_admin)
        assert _put(api_client, url).status_code == 200

    @pytest.mark.parametrize("body", [{}, {"enabled": None}, {"enabled": "maybe"}])
    def test_bad_body_is_400(self, api_client, program_manager_org_user_admin, pm_opportunity, body):
        api_client.force_authenticate(program_manager_org_user_admin)
        assert api_client.put(_url(pm_opportunity), body, format="json").status_code == 400
        assert not Flag.objects.filter(name=MICROPLANNING).exists()

    def test_form_encoded_body_is_refused(self, api_client, program_manager_org_user_admin, pm_opportunity):
        # DRF would read a missing boolean in a form as false.
        api_client.force_authenticate(program_manager_org_user_admin)
        assert api_client.put(_url(pm_opportunity), {}, format="multipart").status_code == 415

    def test_bad_body_from_refused_caller_is_404(self, api_client, org_user_admin, pm_opportunity):
        api_client.force_authenticate(org_user_admin)
        assert api_client.put(_url(pm_opportunity), {}, format="json").status_code == 404

    @pytest.mark.parametrize("method", ["post", "delete"])
    def test_post_and_delete_are_not_allowed(self, api_client, staff_user, pm_opportunity, method):
        api_client.force_authenticate(staff_user)
        assert getattr(api_client, method)(_url(pm_opportunity)).status_code == 405

    def test_anonymous_is_refused(self, api_client, pm_opportunity):
        assert _put(api_client, _url(pm_opportunity)).status_code in (401, 403)


class TestList:
    def test_list_for_managing_org_admin(self, api_client, program_manager_org_user_admin, pm_opportunity):
        FlagFactory(name=MICROPLANNING).opportunities.add(pm_opportunity)
        api_client.force_authenticate(program_manager_org_user_admin)
        response = api_client.get("/api/flags/")
        assert response.status_code == 200
        assert response.json() == [
            {
                "name": MICROPLANNING,
                "opportunities": [
                    {"id": str(pm_opportunity.opportunity_id), "name": pm_opportunity.name, "enabled": True}
                ],
            }
        ]

    def test_list_shows_flag_on_through_program(self, api_client, program_manager_org_user_admin, pm_opportunity):
        FlagFactory(name=MICROPLANNING).programs.add(pm_opportunity.program)
        api_client.force_authenticate(program_manager_org_user_admin)
        [flag] = api_client.get("/api/flags/").json()
        assert flag["opportunities"][0]["enabled"] is True

    def test_list_for_managing_org_admin_before_flag_exists(
        self, api_client, program_manager_org_user_admin, pm_opportunity
    ):
        api_client.force_authenticate(program_manager_org_user_admin)
        [flag] = api_client.get("/api/flags/").json()
        assert flag["opportunities"][0]["enabled"] is False

    def test_list_for_staff_is_any(self, api_client, staff_user):
        FlagFactory(name="session_tracking")
        api_client.force_authenticate(staff_user)
        assert api_client.get("/api/flags/").json() == [
            {"name": MICROPLANNING, "opportunities": "any"},
            {"name": "session_tracking", "opportunities": "any"},
        ]

    def test_list_for_all_org_access_is_any(self, api_client, all_org_access_user):
        api_client.force_authenticate(all_org_access_user)
        assert api_client.get("/api/flags/").json() == [{"name": MICROPLANNING, "opportunities": "any"}]

    def test_list_empty_for_others(self, api_client, org_user_admin, pm_opportunity):
        api_client.force_authenticate(org_user_admin)
        assert api_client.get("/api/flags/").json() == []

    def test_list_needs_read_scope_only(self, api_client, program_manager_org_user_admin, pm_opportunity):
        add_export_only_credentials(api_client, program_manager_org_user_admin)
        assert api_client.get("/api/flags/").status_code == 200
