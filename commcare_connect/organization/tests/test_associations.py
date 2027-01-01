import datetime

import pytest
from django.urls import reverse

from commcare_connect.opportunity.tests.factories import OpportunityFactory, PaymentUnitFactory
from commcare_connect.organization.associations import opportunity_associations, program_associations
from commcare_connect.program.models import ProgramApplicationStatus
from commcare_connect.program.tests.factories import ProgramApplicationFactory, ProgramFactory
from commcare_connect.users.tests.factories import MembershipFactory, OrganizationFactory, UserFactory
from commcare_connect.utils.test_utils import grant_all_org_access


@pytest.fixture
def staff_viewer(db):
    return UserFactory()


@pytest.mark.django_db
class TestProgramAssociations:
    def test_lists_every_role_newest_first(self, organization, staff_viewer):
        ProgramFactory(organization=organization, name="Managed")
        ProgramFactory(funder=organization, name="Funded")
        rejected = ProgramApplicationFactory(organization=organization, status=ProgramApplicationStatus.REJECTED)
        watched = ProgramFactory(name="Watched")
        watched.watchers.add(organization)
        ProgramFactory(name="Unrelated")

        associations = program_associations(organization, staff_viewer)

        assert [(a.name, a.roles, a.status) for a in associations] == [
            ("Watched", ["Watcher"], None),
            (rejected.program.name, ["Implementer"], "Rejected"),
            ("Funded", ["Funder"], None),
            ("Managed", ["Program Manager"], None),
        ]

    def test_lists_a_program_once_with_all_its_roles(self, organization, staff_viewer):
        program = ProgramFactory(organization=organization, funder=organization)
        ProgramApplicationFactory(program=program, organization=organization)

        [association] = program_associations(organization, staff_viewer)

        assert association.roles == ["Program Manager", "Funder", "Implementer"]
        assert association.status == "Invited"

    @pytest.mark.parametrize("role", ["admin", "member", "viewer"])
    def test_links_programs_to_their_card_on_the_program_page_of_the_viewers_organization(self, organization, role):
        program = ProgramFactory(funder=organization, organization__program_manager=True)
        viewer = MembershipFactory(organization=program.organization, role=role).user

        [association] = program_associations(organization, viewer)

        assert association.url == _card_url(program.organization, program)

    def test_links_applied_programs_through_the_applicants_program_page(self, organization):
        application = ProgramApplicationFactory(organization=organization, status=ProgramApplicationStatus.DECLINED)
        viewer = MembershipFactory(organization=organization, role="viewer").user

        [association] = program_associations(organization, viewer)

        assert association.url == _card_url(organization, application.program)

    def test_does_not_link_through_a_program_page_that_leaves_the_program_out(self, organization):
        # A program manager's program page lists the programs it runs, funds or watches, not the ones it applied to.
        organization.program_manager = True
        organization.save()
        ProgramApplicationFactory(organization=organization)
        viewer = MembershipFactory(organization=organization).user

        [association] = program_associations(organization, viewer)

        assert association.url is None

    def test_does_not_link_programs_to_viewers_without_access(self, organization, staff_viewer):
        ProgramFactory(organization=organization)

        [association] = program_associations(organization, staff_viewer)

        assert association.url is None

    def test_links_every_program_for_viewers_with_access_to_all_organizations(self, organization):
        program = ProgramFactory(funder=organization, organization__program_manager=True)

        [association] = program_associations(organization, grant_all_org_access(UserFactory()))

        assert association.url == _card_url(program.organization, program)

    def test_program_links_open_a_page_showing_the_programs_card(self, client, organization):
        program = ProgramFactory(organization__program_manager=True)
        program.watchers.add(organization)
        ProgramApplicationFactory(program=program, organization=OrganizationFactory())
        viewer = MembershipFactory(organization=organization, role="viewer").user
        client.force_login(viewer)
        [association] = program_associations(program.organization, viewer)

        response = client.get(association.url)

        assert response.status_code == 200
        assert f'id="program-{program.slug}"' in response.content.decode()

    def test_applicant_program_links_open_a_page_showing_the_programs_card(self, client, organization):
        application = ProgramApplicationFactory(organization=organization)
        viewer = MembershipFactory(organization=organization, role="viewer").user
        client.force_login(viewer)
        [association] = program_associations(organization, viewer)

        response = client.get(association.url)

        assert response.status_code == 200
        assert f'id="program-{application.program.slug}"' in response.content.decode()


def _card_url(page_organization, program):
    return f"{reverse('program:home', args=(page_organization.slug,))}#program-{program.slug}"


@pytest.mark.django_db
class TestOpportunityAssociations:
    def test_lists_implemented_and_supervised_opportunities_newest_first(self, organization, staff_viewer):
        today = datetime.date.today()
        implemented = OpportunityFactory(
            organization=organization, is_test=False, end_date=today + datetime.timedelta(days=30)
        )
        supervised = OpportunityFactory(
            supervising_organization=organization, is_test=False, end_date=today - datetime.timedelta(days=1)
        )
        test = OpportunityFactory(organization=organization, is_test=True, active=False)
        OpportunityFactory(is_test=False)

        associations = opportunity_associations(organization, staff_viewer)

        assert [(a.name, a.roles, a.status) for a in associations] == [
            (test.name, ["Implementer"], "Inactive"),
            (supervised.name, ["Supervising organization"], "Ended"),
            (implemented.name, ["Implementer"], "Active"),
        ]

    def test_links_opportunities_the_viewer_can_see_through_their_organization(self, organization):
        opportunity = OpportunityFactory(organization=organization, is_test=False)
        watcher = OrganizationFactory()
        opportunity.program.watchers.add(watcher)
        viewer = MembershipFactory(organization=watcher, role="viewer").user

        [association] = opportunity_associations(organization, viewer)

        assert association.url == reverse("opportunity:detail", args=(watcher.slug, opportunity.opportunity_id))

    def test_does_not_link_opportunities_to_viewers_without_access(self, organization, staff_viewer):
        OpportunityFactory(organization=organization, is_test=False)

        [association] = opportunity_associations(organization, staff_viewer)

        assert association.url is None

    def test_opportunity_links_open_the_opportunity(self, client, organization):
        PaymentUnitFactory(opportunity=OpportunityFactory(organization=organization))
        viewer = MembershipFactory(organization=organization, role="viewer").user
        client.force_login(viewer)
        [association] = opportunity_associations(organization, viewer)

        assert client.get(association.url).status_code == 200
