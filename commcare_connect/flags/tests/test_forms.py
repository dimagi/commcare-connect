import pytest

from commcare_connect.flags.forms import FlagForm
from commcare_connect.flags.tests.factories import FlagFactory
from commcare_connect.opportunity.tests.factories import OpportunityFactory

pytestmark = pytest.mark.django_db


def _submit(flag, opportunities, loaded):
    data = {"opportunities": [o.pk for o in opportunities]}
    if loaded is not None:
        data["loaded_opportunities"] = loaded
    return FlagForm(data, instance=flag)


def _loaded_value(flag):
    return FlagForm(instance=flag)["loaded_opportunities"].value()


class TestStaleOpportunities:
    def test_saves_when_unchanged_since_loaded(self, opportunity):
        flag = FlagFactory()
        added = OpportunityFactory()
        flag.opportunities.add(opportunity)
        form = _submit(flag, [opportunity, added], _loaded_value(flag))
        assert form.is_valid(), form.errors
        form.save()
        assert set(flag.opportunities.all()) == {opportunity, added}

    @pytest.mark.parametrize("change", ["added", "removed"])
    def test_refuses_when_changed_since_loaded(self, opportunity, change):
        flag = FlagFactory()
        other = OpportunityFactory()
        flag.opportunities.add(opportunity)
        loaded = _loaded_value(flag)
        # The API changes the flag while the page is open.
        if change == "added":
            flag.opportunities.add(other)
        else:
            flag.opportunities.remove(opportunity)
        expected = set(flag.opportunities.all())

        form = _submit(flag, [opportunity], loaded)

        assert not form.is_valid()
        assert form.non_field_errors().as_data()[0].code == "stale"
        assert set(flag.opportunities.all()) == expected

    @pytest.mark.parametrize("loaded", [None, "", "not,ids"])
    def test_refuses_missing_or_bad_loaded_value(self, opportunity, loaded):
        flag = FlagFactory()
        flag.opportunities.add(opportunity)
        assert not _submit(flag, [opportunity], loaded).is_valid()

    def test_empty_flag_saves_with_empty_loaded_value(self, opportunity):
        flag = FlagFactory()
        form = _submit(flag, [opportunity], _loaded_value(flag))
        assert form.is_valid(), form.errors

    def test_empty_flag_refuses_missing_loaded_value(self, opportunity):
        # A page opened before the check shipped has no such field, so it can't show the list was empty then.
        assert not _submit(FlagFactory(), [opportunity], None).is_valid()
