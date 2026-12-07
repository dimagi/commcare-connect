from datetime import date

import pytest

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
    """An admin of an org that has nothing to do with any opportunity."""
    return MembershipFactory().user


@pytest.fixture
def all_org_access_user(db):
    return grant_all_org_access(UserFactory())
