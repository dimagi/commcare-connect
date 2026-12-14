"""Tests for the phone API that claims an opportunity."""

import datetime
from unittest.mock import patch

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from commcare_connect.opportunity.models import (
    Opportunity,
    OpportunityAccess,
    OpportunityClaim,
    UserInvite,
    UserInviteStatus,
)
from commcare_connect.opportunity.tests.factories import (
    OpportunityAccessFactory,
    OpportunityClaimFactory,
    OpportunityClaimLimitFactory,
    OpportunityFactory,
    PaymentUnitFactory,
    UserInviteFactory,
)
from commcare_connect.users.models import User
from commcare_connect.users.tests.factories import ConnectIdUserLinkFactory, MobileUserFactory
from commcare_connect.utils.error_codes import ErrorCodes


def _setup_opportunity_and_access(mobile_user: User, unit: dict | None = None, **opportunity_kwargs):
    """An opportunity with one payment unit, which `unit` overrides, and `mobile_user`'s access to it."""
    opportunity = OpportunityFactory(**opportunity_kwargs)
    PaymentUnitFactory(opportunity=opportunity, **{"amount": 10, "max_total": 100, "org_amount": 0, **(unit or {})})
    opportunity_access = OpportunityAccessFactory(opportunity=opportunity, user=mobile_user)
    ConnectIdUserLinkFactory(
        user=mobile_user,
        commcare_username="test@ccc-test.commcarehq.org",
        domain=opportunity.deliver_app.cc_domain,
        hq_server=opportunity.hq_server,
    )
    return opportunity, opportunity_access


def _claimable_opportunity(mobile_user: User, **opportunity_kwargs):
    """An opportunity with budget and time left for `mobile_user` to claim, and their access to it."""
    return _setup_opportunity_and_access(
        mobile_user,
        total_budget=1000,
        end_date=datetime.date.today() + datetime.timedelta(days=100),
        **opportunity_kwargs,
    )


def test_claim_endpoint_success(mobile_user: User, api_client: APIClient):
    opportunity, opportunity_access = _claimable_opportunity(mobile_user)
    api_client.force_authenticate(mobile_user)
    response = api_client.post(f"/api/opportunity/{opportunity.id}/claim")
    assert response.status_code == 201
    claim = OpportunityClaim.objects.filter(opportunity_access=opportunity_access)
    assert claim.exists()


def _claim_with_invite(mobile_user, api_client, with_invite=True, **opportunity_kwargs):
    opportunity, access = _claimable_opportunity(mobile_user, **opportunity_kwargs)
    if with_invite:
        UserInviteFactory(opportunity=opportunity, opportunity_access=access, status=UserInviteStatus.invited)
    api_client.force_authenticate(mobile_user)
    response = api_client.post(f"/api/opportunity/{opportunity.id}/claim")
    access.refresh_from_db()
    return response, access


@pytest.mark.django_db
def test_claim_learn_less_accepts_invite(mobile_user: User, api_client: APIClient):
    response, access = _claim_with_invite(mobile_user, api_client, learn_app=None)

    assert response.status_code == 201
    assert OpportunityClaim.objects.filter(opportunity_access=access).exists()
    assert access.accepted is True
    assert access.date_learn_started is None
    assert UserInvite.objects.get(opportunity_access=access).status == UserInviteStatus.accepted


@pytest.mark.django_db
def test_claim_learn_less_without_invite_row(mobile_user: User, api_client: APIClient):
    response, access = _claim_with_invite(mobile_user, api_client, with_invite=False, learn_app=None)

    assert response.status_code == 201
    assert access.accepted is True


@pytest.mark.django_db
def test_claim_with_learn_app_does_not_accept_invite(mobile_user: User, api_client: APIClient):
    response, access = _claim_with_invite(mobile_user, api_client)

    assert response.status_code == 201
    assert access.accepted is False
    assert UserInvite.objects.get(opportunity_access=access).status == UserInviteStatus.invited


@pytest.mark.django_db
@pytest.mark.parametrize("learn_less, retries_hq_user", [(True, True), (False, False)])
def test_claim_retry_after_hq_failure(learn_less, retries_hq_user, mobile_user: User, api_client: APIClient):
    """A learn-less claim is the only place the worker's HQ user is made, so a retry after HQ failed must try
    again rather than answer "already claimed". Learn opportunities keep today's behaviour."""
    kwargs = {"learn_app": None} if learn_less else {}
    opportunity, _ = _claimable_opportunity(mobile_user, **kwargs)
    api_client.force_authenticate(mobile_user)
    url = f"/api/opportunity/{opportunity.id}/claim"
    with patch("commcare_connect.users.helpers.create_hq_user_and_link", return_value=False):
        assert api_client.post(url).status_code == 400

    with patch("commcare_connect.users.helpers.create_hq_user_and_link", return_value=True) as mock_create:
        response = api_client.post(url)

    assert response.status_code == 200
    assert mock_create.called is retries_hq_user


@pytest.mark.django_db
def test_claim_locks_the_workers_access(mobile_user: User, api_client: APIClient):
    """Concurrent retries of one learn-less claim would otherwise race to create the worker's HQ user link."""
    opportunity, access = _claimable_opportunity(mobile_user, learn_app=None)
    OpportunityClaimFactory(opportunity_access=access)
    api_client.force_authenticate(mobile_user)

    with CaptureQueriesContext(connection) as queries:
        api_client.post(f"/api/opportunity/{opportunity.id}/claim")

    access_table = OpportunityAccess._meta.db_table
    assert any(f'FOR UPDATE OF "{access_table}"' in query["sql"] for query in queries.captured_queries)


@pytest.mark.django_db
def test_claim_endpoint_budget_exhausted(opportunity: Opportunity, api_client: APIClient):
    pu = PaymentUnitFactory(opportunity=opportunity, amount=10, max_total=100)
    opportunity.total_budget = 10 * 100
    opportunity.total_budget += 100 * pu.org_amount
    opportunity.end_date = datetime.date.today() + datetime.timedelta(days=100)
    opportunity.save()

    mobile_user_1 = MobileUserFactory()
    opportunity_access_1 = OpportunityAccessFactory(opportunity=opportunity, user=mobile_user_1)
    ConnectIdUserLinkFactory(
        user=mobile_user_1,
        commcare_username="test_1@ccc-test.commcarehq.org",
        domain=opportunity.deliver_app.cc_domain,
        hq_server=opportunity.hq_server,
    )
    api_client.force_authenticate(mobile_user_1)
    response = api_client.post(f"/api/opportunity/{opportunity.id}/claim")
    assert response.status_code == 201
    claim = OpportunityClaim.objects.filter(opportunity_access=opportunity_access_1)
    assert claim.exists()

    mobile_user_2 = MobileUserFactory()
    OpportunityAccessFactory(opportunity=opportunity, user=mobile_user_2)
    ConnectIdUserLinkFactory(
        user=mobile_user_2,
        commcare_username="test_2@ccc-test.commcarehq.org",
        domain=opportunity.deliver_app.cc_domain,
        hq_server=opportunity.hq_server,
    )
    api_client.force_authenticate(mobile_user_2)
    response = api_client.post(f"/api/opportunity/{opportunity.id}/claim")
    assert response.status_code == 400
    assert response.json()["error_code"] == ErrorCodes.OPPORTUNITY_FULL


def test_claim_endpoint_already_claimed_opportunity(mobile_user: User, api_client: APIClient):
    response, opportunity_access = _claim_with_invite(mobile_user, api_client, with_invite=False)
    assert response.status_code == 201
    assert OpportunityClaim.objects.filter(opportunity_access=opportunity_access).exists()

    response = api_client.post(f"/api/opportunity/{opportunity_access.opportunity_id}/claim")
    assert response.status_code == 200
    assert response.data == {"error_code": ErrorCodes.OPPORTUNITY_ALREADY_CLAIMED}


@pytest.mark.parametrize(
    "case, error_code",
    [
        ({"total_budget": 1000, "days_until_end": -100, "visit_amount": 10}, ErrorCodes.OPPORTUNITY_ENDED),
        # The budget doesn't cover a single visit.
        ({"total_budget": 1, "days_until_end": 100, "visit_amount": 2}, ErrorCodes.OPPORTUNITY_FULL),
        # The budget covers one visit, but not the worker's full limit of 100 visits.
        ({"total_budget": 3, "days_until_end": 100, "visit_amount": 2}, ErrorCodes.OPPORTUNITY_FULL),
    ],
    ids=["end_date_exceeded", "less_budget_than_visit", "budget_for_partial_limit"],
)
def test_claim_endpoint_rejects_claim(mobile_user: User, api_client: APIClient, case, error_code):
    opportunity, opportunity_access = _setup_opportunity_and_access(
        mobile_user,
        unit={"amount": case["visit_amount"]},
        total_budget=case["total_budget"],
        end_date=datetime.date.today() + datetime.timedelta(days=case["days_until_end"]),
    )
    api_client.force_authenticate(mobile_user)
    response = api_client.post(f"/api/opportunity/{opportunity.id}/claim")
    assert response.status_code == 400
    assert response.json()["error_code"] == error_code
    assert not OpportunityClaim.objects.filter(opportunity_access=opportunity_access).exists()


@pytest.mark.parametrize(
    "case, expected_status",
    [
        # One unit of 10 x 100 visits: the budget must cover all 1000.
        ({"total_budget": 1000}, 201),
        ({"total_budget": 999}, 400),
        # Org pay counts towards the budget: 10 + 2 per visit x 100 visits.
        ({"total_budget": 1000, "org_amount": 2}, 400),
        ({"total_budget": 1200, "org_amount": 2}, 201),
        # Every payment unit counts: an extra unit of (1 + 1) x 10 visits adds 20.
        ({"total_budget": 1019, "extra_payment_unit": True}, 400),
        ({"total_budget": 1020, "extra_payment_unit": True}, 201),
        # Only the budget left after existing claims counts: another worker holds 10 x 100 visits.
        ({"total_budget": 2000, "existing_claim_visits": 100}, 201),
        ({"total_budget": 1999, "existing_claim_visits": 100}, 400),
    ],
)
def test_claim_endpoint_requires_budget_for_full_limit(
    mobile_user: User, api_client: APIClient, case, expected_status
):
    opportunity, opportunity_access = _setup_opportunity_and_access(
        mobile_user,
        unit={"org_amount": case.get("org_amount", 0)},
        total_budget=case["total_budget"],
        end_date=datetime.date.today() + datetime.timedelta(days=100),
    )
    existing_claim_visits = case.get("existing_claim_visits", 0)
    if existing_claim_visits:
        OpportunityClaimLimitFactory(
            opportunity_claim=OpportunityClaimFactory(
                opportunity_access=OpportunityAccessFactory(opportunity=opportunity)
            ),
            payment_unit=opportunity.paymentunit_set.get(),
            max_visits=existing_claim_visits,
        )
    if case.get("extra_payment_unit"):
        PaymentUnitFactory(opportunity=opportunity, amount=1, org_amount=1, max_total=10)

    api_client.force_authenticate(mobile_user)
    response = api_client.post(f"/api/opportunity/{opportunity.id}/claim")

    assert response.status_code == expected_status
    if expected_status == 400:
        assert response.json()["error_code"] == ErrorCodes.OPPORTUNITY_FULL
        assert not OpportunityClaim.objects.filter(opportunity_access=opportunity_access).exists()
    else:
        _assert_full_claim_limits(opportunity, opportunity_access)


def _assert_full_claim_limits(opportunity: Opportunity, opportunity_access: OpportunityAccess):
    claim = OpportunityClaim.objects.get(opportunity_access=opportunity_access)
    limits = {limit.payment_unit_id: limit.max_visits for limit in claim.opportunityclaimlimit_set.all()}
    assert limits == {pu.id: pu.max_total for pu in opportunity.paymentunit_set.all()}
