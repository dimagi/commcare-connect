from http import HTTPStatus

import pytest
from django.urls import reverse, reverse_lazy
from django_tables2 import RequestConfig
from waffle.testutils import override_switch

from commcare_connect.flags.switch_names import SOLICITATIONS
from commcare_connect.organization.filters import SolicitationDirectoryFilterSet
from commcare_connect.organization.tables import SolicitationDirectoryTable
from commcare_connect.program.tests.factories import ProgramFactory
from commcare_connect.solicitation.models import Solicitation
from commcare_connect.solicitation.tests.factories import SolicitationFactory
from commcare_connect.users.tests.factories import OrganizationFactory

Status = Solicitation.Status


def _filtered_solicitations(params):
    return set(SolicitationDirectoryFilterSet(params, queryset=Solicitation.objects.all()).qs)


@pytest.fixture
def directory_client(client, user_with_directory_access):
    client.force_login(user_with_directory_access)
    with override_switch(SOLICITATIONS, active=True):
        yield client


@pytest.mark.django_db
class TestSolicitationDirectoryFilterSet:
    @pytest.mark.parametrize("search", ["malaria", "umoja", "outreach"])
    def test_search_matches_title_organization_and_program(self, search):
        solicitation = SolicitationFactory(
            title="Malaria pilot",
            organization__name="Umoja Health Trust",
            program=ProgramFactory(name="Outreach"),
        )
        SolicitationFactory(title="Unrelated")

        assert _filtered_solicitations({"search": search}) == {solicitation}

    def test_organization_filter_lists_program_managers_by_name(self):
        program_manager = OrganizationFactory(name="Umoja Health Trust", program_manager=True)
        OrganizationFactory(program_manager=False)

        choices = SolicitationDirectoryFilterSet({}, queryset=Solicitation.objects.all()).form["organization"]
        assert [(choice.data["value"].value, choice.data["label"]) for choice in choices] == [
            (program_manager.pk, "Umoja Health Trust")
        ]

    def test_only_program_manager_organizations_solicitations_are_listed(self):
        program_manager = SolicitationFactory()
        SolicitationFactory(organization__program_manager=False)

        assert _filtered_solicitations({}) == {program_manager}

    def test_test_organizations_solicitations_are_listed_only_when_asked_for(self):
        real = SolicitationFactory()
        test = SolicitationFactory(organization__is_test=True)

        assert _filtered_solicitations({}) == {real}
        assert _filtered_solicitations({"organization_test": "on"}) == {test}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "factory_kwargs, url_names",
    [
        ({"status": Status.DRAFT}, {"details", "cancel"}),
        ({"scheduled": True}, {"invitations"}),
        ({"status": Status.ACTIVE}, {"details", "invitations", "close", "cancel"}),
        ({"status": Status.CLOSED}, set()),
        ({"status": Status.CANCELLED}, set()),
    ],
)
def test_row_actions_link_to_the_solicitations_organization(rf, user_with_directory_access, factory_kwargs, url_names):
    solicitation = SolicitationFactory(**factory_kwargs)
    table = SolicitationDirectoryTable([solicitation])
    request = rf.get(reverse("organization_directory:solicitations"))
    request.user = user_with_directory_access
    RequestConfig(request).configure(table)
    actions = table.rows[0].get_cell("actions")

    args = (solicitation.organization.slug, solicitation.solicitation_id)
    linked = {
        name
        for name in ("details", "invitations", "close", "cancel")
        if reverse(f"solicitation:{name}", args=args) in actions
    }
    assert linked == url_names


@pytest.mark.django_db
class TestSolicitationDirectoryListView:
    def test_lists_every_organizations_solicitations(self, directory_client):
        solicitations = SolicitationFactory.create_batch(2)

        response = directory_client.get(reverse("organization_directory:solicitations"))

        assert response.status_code == HTTPStatus.OK
        assert set(response.context["table"].data) == set(solicitations)
        assert response.context["solicitations_count"] == 2

    @pytest.mark.parametrize("switch_active", [True, False])
    def test_tab_and_its_count_only_while_the_switch_is_on(self, client, user_with_directory_access, switch_active):
        client.force_login(user_with_directory_access)

        with override_switch(SOLICITATIONS, active=switch_active):
            response = client.get(reverse("organization_directory:list"))

        assert (reverse("organization_directory:solicitations") in response.content.decode()) == switch_active
        assert ("solicitations_count" in response.context) == switch_active


@pytest.mark.django_db
class TestSolicitationDirectoryCreateView:
    url = reverse_lazy("organization_directory:solicitation_create")

    def test_sends_staff_to_the_organizations_solicitation_form(self, directory_client, program_manager_org):
        response = directory_client.post(self.url, {"organization": program_manager_org.pk})

        assert response.headers["HX-Redirect"] == reverse("solicitation:create", args=[program_manager_org.slug])

    def test_only_program_manager_organizations_can_be_picked(self, directory_client, organization):
        response = directory_client.post(self.url, {"organization": organization.pk}, headers={"HX-Request": "true"})

        assert "HX-Redirect" not in response.headers
        assert response.context["form"].errors.keys() == {"organization"}
