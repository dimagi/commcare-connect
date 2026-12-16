from unittest.mock import patch

import pytest
from django.core.cache import cache
from django.test import RequestFactory
from waffle import flag_is_active

from commcare_connect.flags.models import Flag
from commcare_connect.flags.tests.factories import FlagFactory
from commcare_connect.opportunity.tests.factories import OpportunityAccessFactory, OpportunityFactory
from commcare_connect.program.tests.factories import ProgramFactory
from commcare_connect.users.tests.factories import MembershipFactory, OrganizationFactory, UserFactory


@pytest.fixture
def flag():
    return FlagFactory()


@pytest.fixture
def program():
    return ProgramFactory()


@pytest.mark.django_db
class TestFlagModel:
    def setup_method(self):
        cache.clear()

    def test_flag_enabled(self, flag, organization, opportunity, program):
        flag.organizations.add(organization)
        assert flag.is_active_for(organization) is True

        flag.opportunities.add(opportunity)
        assert flag.is_active_for(opportunity) is True

        flag.programs.add(program)
        assert flag.is_active_for(program) is True

    def test_flag_not_enabled(self, flag, opportunity):
        flag.opportunities.add(opportunity)
        another_opp = OpportunityFactory()
        assert flag.is_active_for(another_opp) is False

    def test_invalid_object(self, flag):
        invalid_obj = {"name": "test"}
        assert flag.is_active_for(invalid_obj) is False

    def test_unsaved_flag_is_not_active_for(self, opportunity):
        """A transient Flag (no pk) — e.g. waffle's default for a missing flag — must
        not blow up when its M2M relations are checked during a flag lookup."""
        transient_flag = Flag(name="open_chat_studio_widget")
        assert transient_flag.pk is None
        assert transient_flag.is_active_for(opportunity) is False

    def test_active_flags_for_user(self):
        user = UserFactory()
        user_flag = FlagFactory()
        FlagFactory()

        user_flag.users.add(user)
        active_flags = Flag.active_flags_for_user(user)
        assert active_flags.count() == 1
        assert active_flags[0] == user_flag

    def test_active_flags_for_user_segments(self):
        user = UserFactory()

        organization = OrganizationFactory()
        MembershipFactory(user=user, organization=organization)

        opportunity = OpportunityFactory()
        OpportunityAccessFactory(user=user, opportunity=opportunity)

        program = ProgramFactory(organization=organization)

        org_flag = FlagFactory()
        org_flag.organizations.add(organization)

        opportunity_flag = FlagFactory()
        opportunity_flag.opportunities.add(opportunity)

        program_flag = FlagFactory()
        program_flag.programs.add(program)

        FlagFactory()  # unrelated to user

        active_flags = Flag.active_flags_for_user(user)
        assert active_flags.count() == 3
        assert set(active_flags) == {org_flag, opportunity_flag, program_flag}

    def test_cache_is_invalidated_when_relation_membership_changes(self, flag, organization):
        assert flag.is_active_for(organization) is False  # populates cache with CACHE_EMPTY

        flag.organizations.add(organization)
        assert flag.is_active_for(organization) is True

        flag.organizations.remove(organization)
        assert flag.is_active_for(organization) is False

    def test_active_flags_for_user_role_flags(self):
        user = UserFactory(is_staff=True)
        staff_flag = FlagFactory(staff=True)
        everyone_flag = FlagFactory(everyone=True)
        FlagFactory(superusers=True)
        FlagFactory()  # unrelated to user

        active_flags = Flag.active_flags_for_user(user, include_role_flags=True)
        assert active_flags.count() == 2
        assert set(active_flags) == {staff_flag, everyone_flag}


@pytest.mark.django_db
class TestFlagIsActiveRequest:
    def setup_method(self):
        cache.clear()

    @pytest.mark.parametrize("scope", ["opportunity", "program", "organization"])
    def test_flag_active_for_request_scoped_to_object(self, organization, opportunity, scope):
        flag = FlagFactory()
        user = UserFactory()
        MembershipFactory(user=user, organization=organization)

        request = RequestFactory().get("/")
        request.user = user
        request.org = organization

        if scope == "opportunity":
            flag.opportunities.add(opportunity)
            request.opportunity = opportunity
        elif scope == "program":
            program = ProgramFactory(organization=organization)
            opportunity.program = program
            opportunity.save(update_fields=["program"])
            flag.programs.add(program)
            request.opportunity = opportunity
        elif scope == "organization":
            flag.organizations.add(organization)

        assert flag_is_active(request, flag.name) is True

    def test_flag_not_scoped_to_request_context_is_inactive(self, organization, opportunity):
        flag = FlagFactory()
        flag.organizations.add(OrganizationFactory())

        request = RequestFactory().get("/")
        request.user = UserFactory()
        request.org = organization
        request.opportunity = opportunity

        assert flag_is_active(request, flag.name) is False


@pytest.mark.django_db
class TestFlagCacheFlush:
    @pytest.mark.parametrize("change", ["add", "remove"])
    def test_flushes_again_after_commit(self, flag, opportunity, django_capture_on_commit_callbacks, change):
        # The flush during the change runs before the transaction commits, so a request reading in between
        # would cache the old state. Flushing again after the commit clears that.
        if change == "remove":
            flag.opportunities.add(opportunity)
        with patch.object(Flag, "flush") as flush:
            with django_capture_on_commit_callbacks() as callbacks:
                getattr(flag.opportunities, change)(opportunity)
            flush.assert_called_once()  # waffle's flush, before the commit
            flush.reset_mock()
            for callback in callbacks:
                callback()
        flush.assert_called_once()
