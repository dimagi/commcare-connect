from datetime import date

import pytest
from django.core.cache import cache

from commcare_connect.flags.flag_names import LEARN_LESS_OPPORTUNITIES
from commcare_connect.flags.tests.factories import FlagFactory
from commcare_connect.opportunity.tests.factories import (
    ExchangeRateFactory,
    OpportunityAccessFactory,
    PaymentUnitFactory,
)


@pytest.fixture
def clear_flag_cache():
    # Waffle caches flags in Redis and invalidates on commit, which never happens in a test, so a flag from an
    # earlier test can be served from the cache.
    cache.clear()


@pytest.fixture
def learn_less_flag(clear_flag_cache, opportunity):
    """The learn_less_opportunities flag, on for the `opportunity` fixture's program."""
    flag = FlagFactory(name=LEARN_LESS_OPPORTUNITIES, everyone=None)
    flag.programs.add(opportunity.program)
    return flag


@pytest.fixture
def billing_setup(db):
    """A USD opportunity (exchange rate 1) with a payment unit worth 100 FLW pay + 20 org pay."""
    access = OpportunityAccessFactory()
    payment_unit = PaymentUnitFactory(opportunity=access.opportunity, amount=100, org_amount=20)
    ExchangeRateFactory(currency_code="USD", rate=1, rate_date=date(2020, 1, 1))
    return access, payment_unit
