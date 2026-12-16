import pytest

from commcare_connect.flags.access import ToggleableFlag, can_toggle, toggleable_flags
from commcare_connect.flags.flag_names import MICROPLANNING
from commcare_connect.flags.tests.factories import FlagFactory
from commcare_connect.opportunity.tests.factories import OpportunityFactory
from commcare_connect.program.tests.factories import ProgramFactory
from commcare_connect.program.utils import opportunities_where_user_is_managing_org_admin, user_is_managing_org_admin
from commcare_connect.users.tests.factories import MembershipFactory


@pytest.mark.django_db
class TestCanToggle:
    def test_staff_can_toggle_any_flag(self, staff_user, pm_opportunity):
        assert can_toggle(staff_user, "anything", pm_opportunity)

    def test_managing_org_admin_can_toggle_microplanning_on_their_opportunity(
        self, program_manager_org_user_admin, pm_opportunity
    ):
        assert can_toggle(program_manager_org_user_admin, MICROPLANNING, pm_opportunity)

    def test_managing_org_admin_cannot_toggle_other_flags(self, program_manager_org_user_admin, pm_opportunity):
        assert not can_toggle(program_manager_org_user_admin, "session_tracking", pm_opportunity)

    @pytest.mark.parametrize("who", ["org_user_admin", "program_manager_org_user_member", "user"])
    def test_others_cannot_toggle_microplanning(self, request, who, pm_opportunity):
        assert not can_toggle(request.getfixturevalue(who), MICROPLANNING, pm_opportunity)

    def test_managing_org_admin_cannot_toggle_another_opportunity(
        self, program_manager_org_user_admin, pm_opportunity
    ):
        assert not can_toggle(program_manager_org_user_admin, MICROPLANNING, OpportunityFactory())


@pytest.mark.django_db
class TestToggleableFlags:
    def test_managing_org_admin_list_has_only_their_opportunities(
        self, program_manager_org_user_admin, pm_opportunity
    ):
        OpportunityFactory()
        [flag] = toggleable_flags(program_manager_org_user_admin)
        assert flag.name == MICROPLANNING
        assert flag.opportunities == [pm_opportunity]
        assert flag.opportunities[0].enabled is False

    @pytest.mark.parametrize("who", ["org_user_admin", "program_manager_org_user_member", "user"])
    def test_list_empty_for_others(self, request, who, pm_opportunity):
        assert toggleable_flags(request.getfixturevalue(who)) == []

    def test_staff_list_is_any(self, staff_user):
        FlagFactory(name="session_tracking")
        assert toggleable_flags(staff_user) == [
            ToggleableFlag(MICROPLANNING),
            ToggleableFlag("session_tracking"),
        ]

    def test_all_org_access_list_is_any(self, all_org_access_user, pm_opportunity):
        assert toggleable_flags(all_org_access_user) == [ToggleableFlag(MICROPLANNING)]

    def test_program_owner_that_runs_the_opportunity_is_not_managing(
        self, program_manager_org, program_manager_org_user_admin
    ):
        own = OpportunityFactory(
            organization=program_manager_org, program=ProgramFactory(organization=program_manager_org)
        )
        assert not can_toggle(program_manager_org_user_admin, MICROPLANNING, own)
        assert toggleable_flags(program_manager_org_user_admin) == []


@pytest.mark.django_db
@pytest.mark.parametrize("org_key", ["delivery", "supervisor", "program_org", "funder", "watcher", "unrelated"])
def test_managed_opportunities_agree_with_user_is_managing_org_admin(opp_orgs, pm_opportunity, org_key):
    user = MembershipFactory(organization=opp_orgs[org_key], role="admin").user
    assert (pm_opportunity in opportunities_where_user_is_managing_org_admin(user)) == user_is_managing_org_admin(
        user, pm_opportunity
    )
