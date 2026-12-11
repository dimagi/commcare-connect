from datetime import date

import pytest
from django.core.cache import cache

from commcare_connect.flags.flag_names import LEARN_LESS_OPPORTUNITIES
from commcare_connect.flags.tests.factories import FlagFactory
from commcare_connect.opportunity.tests.factories import (
    ExchangeRateFactory,
    OpportunityAccessFactory,
    OpportunityFactory,
    PaymentUnitFactory,
)
from commcare_connect.program.tests.factories import ProgramFactory
from commcare_connect.users.tests.factories import MembershipFactory, UserFactory
from commcare_connect.utils.test_utils import grant_all_org_access


@pytest.fixture
def billing_setup(db):
    """A USD opportunity (exchange rate 1) with a payment unit worth 100 FLW pay + 20 org pay."""
    access = OpportunityAccessFactory()
    payment_unit = PaymentUnitFactory(opportunity=access.opportunity, amount=100, org_amount=20)
    ExchangeRateFactory(currency_code="USD", rate=1, rate_date=date(2020, 1, 1))
    return access, payment_unit


@pytest.fixture
def active_opportunity(program_manager_org, organization):
    program = ProgramFactory(organization=program_manager_org)
    opportunity = OpportunityFactory(program=program, organization=organization, active=True)
    PaymentUnitFactory(opportunity=opportunity)
    return opportunity


@pytest.fixture
def unrelated_org_admin(db):
    """A user who is an admin of an unrelated organization."""
    return MembershipFactory().user


@pytest.fixture
def all_org_access_user(db):
    return grant_all_org_access(UserFactory())


@pytest.fixture
def clear_flag_cache():
    # Waffle caches flags in Redis and invalidates on commit, which never happens in a test, so a flag from an
    # earlier test can be served from the cache.
    cache.clear()


@pytest.fixture
def learn_less_flag(clear_flag_cache, opportunity):
    """The learn_less_opportunities flag, on for the organization that manages the `opportunity` fixture's program."""
    flag = FlagFactory(name=LEARN_LESS_OPPORTUNITIES, everyone=None)
    flag.organizations.add(opportunity.program.organization)
    return flag
