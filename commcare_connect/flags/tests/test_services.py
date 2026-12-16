import logging

import pytest

from commcare_connect.flags.flag_names import MICROPLANNING
from commcare_connect.flags.models import Flag
from commcare_connect.flags.services import FlagNotFound, disable_flag, enable_flag, flag_enabled
from commcare_connect.flags.tests.factories import FlagFactory
from commcare_connect.opportunity.tests.factories import OpportunityFactory


@pytest.mark.django_db
class TestEnableDisable:
    def test_enable_creates_microplanning_row_and_adds_opportunity(self, pm_opportunity, user):
        enable_flag(MICROPLANNING, pm_opportunity, user)
        assert Flag.objects.get(name=MICROPLANNING).opportunities.filter(pk=pm_opportunity.pk).exists()

    def test_enable_twice_is_a_no_op(self, pm_opportunity, user):
        enable_flag(MICROPLANNING, pm_opportunity, user)
        enable_flag(MICROPLANNING, pm_opportunity, user)
        assert Flag.objects.get(name=MICROPLANNING).opportunities.count() == 1

    def test_enable_existing_non_rule_flag(self, pm_opportunity, user):
        FlagFactory(name="session_tracking")
        enable_flag("session_tracking", pm_opportunity, user)
        assert flag_enabled("session_tracking", pm_opportunity)

    def test_disable_removes(self, pm_opportunity, user):
        enable_flag(MICROPLANNING, pm_opportunity, user)
        disable_flag(MICROPLANNING, pm_opportunity, user)
        assert not Flag.objects.get(name=MICROPLANNING).opportunities.exists()

    def test_disable_logs_only_a_real_change(self, pm_opportunity, user, caplog):
        FlagFactory(name=MICROPLANNING)
        with caplog.at_level(logging.INFO, logger="commcare_connect.flags.services"):
            disable_flag(MICROPLANNING, pm_opportunity, user)
            assert not caplog.records
            enable_flag(MICROPLANNING, pm_opportunity, user)
            disable_flag(MICROPLANNING, pm_opportunity, user)
        assert [r.getMessage().split(" for ")[0] for r in caplog.records] == [
            f"flag {MICROPLANNING} enabled",
            f"flag {MICROPLANNING} disabled",
        ]

    def test_disable_without_row(self, pm_opportunity, user):
        disable_flag(MICROPLANNING, pm_opportunity, user)
        assert not Flag.objects.filter(name=MICROPLANNING).exists()


@pytest.mark.django_db
class TestFlagEnabled:
    def test_set_on_opportunity(self, pm_opportunity):
        FlagFactory(name=MICROPLANNING).opportunities.add(pm_opportunity)
        assert flag_enabled(MICROPLANNING, pm_opportunity)

    @pytest.mark.usefixtures("opp_orgs")
    @pytest.mark.parametrize(
        "set_flag",
        [
            lambda flag, opp: flag.programs.add(opp.program),
            lambda flag, opp: flag.organizations.add(opp.organization),
            lambda flag, opp: flag.organizations.add(opp.supervising_organization),
        ],
        ids=["program", "organization", "supervising_organization"],
    )
    def test_on_through_program_or_organization(self, pm_opportunity, user, set_flag):
        set_flag(FlagFactory(name=MICROPLANNING), pm_opportunity)
        assert flag_enabled(MICROPLANNING, pm_opportunity)
        # Disabling only clears the opportunity's own setting.
        disable_flag(MICROPLANNING, pm_opportunity, user)
        assert flag_enabled(MICROPLANNING, pm_opportunity)

    @pytest.mark.parametrize("org", ["program_manager_org", "funder_org", "watcher_org"])
    def test_off_for_other_related_orgs(self, request, opp_orgs, pm_opportunity, org):
        FlagFactory(name=MICROPLANNING).organizations.add(request.getfixturevalue(org))
        assert not flag_enabled(MICROPLANNING, pm_opportunity)

    def test_off_when_set_on_another_opportunity(self, pm_opportunity):
        FlagFactory(name=MICROPLANNING).opportunities.add(OpportunityFactory())
        assert not flag_enabled(MICROPLANNING, pm_opportunity)

    def test_customer_flag_without_row(self, pm_opportunity):
        assert not flag_enabled(MICROPLANNING, pm_opportunity)


@pytest.mark.django_db
@pytest.mark.parametrize("call", [flag_enabled, disable_flag, enable_flag])
def test_unknown_flag_raises(pm_opportunity, user, call):
    args = (pm_opportunity,) if call is flag_enabled else (pm_opportunity, user)
    with pytest.raises(FlagNotFound):
        call("nope", *args)
    assert not Flag.objects.filter(name="nope").exists()
