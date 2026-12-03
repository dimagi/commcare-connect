import pytest

from commcare_connect.flags.flag_names import LEARN_LESS_OPPORTUNITIES
from commcare_connect.flags.tests.factories import FlagFactory
from commcare_connect.opportunity.learn_less import phone_visible
from commcare_connect.opportunity.models import Opportunity
from commcare_connect.opportunity.tests.factories import OpportunityFactory


def _enable(flag, level, opportunity, user):
    if level == "user":
        flag.users.add(user)
    elif level == "opportunity":
        flag.opportunities.add(opportunity)
    elif level == "program":
        flag.programs.add(opportunity.program)
    elif level == "organization":
        flag.organizations.add(opportunity.program.organization)


@pytest.mark.django_db
@pytest.mark.usefixtures("clear_flag_cache")
@pytest.mark.parametrize(
    "level, visible",
    [
        ("everyone", True),
        ("opportunity", True),
        ("program", True),
        ("organization", True),
        ("user", False),
        ("none", False),
    ],
)
def test_phone_visible_learn_less_levels(level, visible, user):
    learn_less = OpportunityFactory(learn_app=None)
    flag = FlagFactory(name=LEARN_LESS_OPPORTUNITIES, everyone=True if level == "everyone" else None)
    _enable(flag, level, learn_less, user)
    assert (learn_less in phone_visible(Opportunity.objects.all())) is visible


@pytest.mark.django_db
def test_phone_visible_keeps_learn_opportunities(opportunity, clear_flag_cache):
    FlagFactory(name=LEARN_LESS_OPPORTUNITIES, everyone=None)
    assert list(phone_visible(Opportunity.objects.filter(pk=opportunity.pk))) == [opportunity]


@pytest.mark.django_db
def test_phone_visible_without_flag_row(opportunity, clear_flag_cache):
    learn_less = OpportunityFactory(learn_app=None)
    visible = set(phone_visible(Opportunity.objects.filter(pk__in=[opportunity.pk, learn_less.pk])))
    assert visible == {opportunity}
