from unittest.mock import patch

import pytest

from commcare_connect.flags import services
from commcare_connect.flags.models import Flag
from commcare_connect.flags.services import add_opportunity_to_flag, remove_opportunity_from_flag
from commcare_connect.flags.tests.factories import FlagFactory

pytestmark = pytest.mark.django_db


class TestAddOpportunityToFlag:
    def test_adds(self, opportunity):
        flag = FlagFactory()
        add_opportunity_to_flag(flag.name, opportunity)
        assert list(flag.opportunities.all()) == [opportunity]

    def test_missing_flag_is_not_created(self, opportunity):
        with pytest.raises(Flag.DoesNotExist):
            add_opportunity_to_flag("new_flag", opportunity)
        assert not Flag.objects.filter(name="new_flag").exists()

    def test_creates_a_missing_flag_when_asked(self, opportunity):
        add_opportunity_to_flag("new_flag", opportunity, create=True)
        flag = Flag.objects.get(name="new_flag")
        assert flag.everyone is None
        assert list(flag.opportunities.all()) == [opportunity]

    def test_flag_created_meanwhile_by_another_request(self, opportunity):
        # The first locked lookup finds nothing, then another request creates the flag and adds the opportunity.
        real_locked_flag = services._locked_flag

        def created_meanwhile(flag_name):
            if not Flag.objects.filter(name=flag_name).exists():
                FlagFactory(name=flag_name).opportunities.add(opportunity)
                return None
            return real_locked_flag(flag_name)

        with patch.object(services, "_locked_flag", side_effect=created_meanwhile):
            add_opportunity_to_flag("new_flag", opportunity, create=True)
        assert list(Flag.objects.get(name="new_flag").opportunities.all()) == [opportunity]

    def test_already_on(self, opportunity):
        flag = FlagFactory()
        flag.opportunities.add(opportunity)
        add_opportunity_to_flag(flag.name, opportunity)
        assert list(flag.opportunities.all()) == [opportunity]


class TestRemoveOpportunityFromFlag:
    def test_removes(self, opportunity):
        flag = FlagFactory()
        flag.opportunities.add(opportunity)
        remove_opportunity_from_flag(flag.name, opportunity)
        assert not flag.opportunities.exists()

    @pytest.mark.parametrize("flag_exists", [True, False], ids=["not_on", "missing_flag"])
    def test_not_on(self, opportunity, flag_exists):
        if flag_exists:
            FlagFactory(name="some_flag")
        remove_opportunity_from_flag("some_flag", opportunity)
        assert Flag.objects.filter(name="some_flag").exists() is flag_exists
