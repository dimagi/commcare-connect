from datetime import timedelta
from unittest import mock

import pytest
from django.utils.timezone import now

from commcare_connect.opportunity.services import find_missing_workers, suspend_workers, unsuspend_workers
from commcare_connect.opportunity.tests.factories import OpportunityAccessFactory, OpportunityFactory


@pytest.fixture
def access(opportunity, mobile_user):
    return OpportunityAccessFactory(opportunity=opportunity, user=mobile_user)


@pytest.fixture
def suspended_access(opportunity):
    return OpportunityAccessFactory(
        opportunity=opportunity,
        suspended=True,
        suspension_reason="old",
        suspension_date=now() - timedelta(days=3),
    )


def test_find_missing_workers_keeps_request_order(opportunity):
    access = OpportunityAccessFactory(opportunity=opportunity)
    other = OpportunityAccessFactory(opportunity=OpportunityFactory())

    missing = find_missing_workers(opportunity, ["nobody", access.user.username, other.user.username])

    assert missing == ["nobody", other.user.username]


def test_suspend_workers_sets_fields(opportunity, access):
    before = now()

    suspend_workers(opportunity, [access.user.username], reason="fraud")

    access.refresh_from_db()
    assert access.suspended is True
    assert access.suspension_reason == "fraud"
    assert access.suspension_date >= before


def test_suspend_workers_leaves_already_suspended_alone(opportunity, access, suspended_access):
    old_date = suspended_access.suspension_date

    suspend_workers(opportunity, [access.user.username, suspended_access.user.username], reason="new")

    access.refresh_from_db()
    suspended_access.refresh_from_db()
    assert access.suspension_reason == "new"
    assert suspended_access.suspension_reason == "old"
    assert suspended_access.suspension_date == old_date


def test_suspend_workers_only_touches_this_opportunity(opportunity, access):
    elsewhere = OpportunityAccessFactory(user=access.user, opportunity=OpportunityFactory())

    suspend_workers(opportunity, [access.user.username])

    elsewhere.refresh_from_db()
    assert elsewhere.suspended is False


def test_unsuspend_workers_keeps_reason_and_date(opportunity, suspended_access):
    old_date = suspended_access.suspension_date

    unsuspend_workers(opportunity, [suspended_access.user.username])

    suspended_access.refresh_from_db()
    assert suspended_access.suspended is False
    assert suspended_access.suspension_reason == "old"
    assert suspended_access.suspension_date == old_date


@pytest.mark.parametrize("service", [suspend_workers, unsuspend_workers])
def test_clears_access_cache_after_commit(
    opportunity, access, suspended_access, django_capture_on_commit_callbacks, service
):
    usernames = [access.user.username, suspended_access.user.username]
    with mock.patch("commcare_connect.opportunity.services.remove_opportunity_access_cache") as clear:
        with django_capture_on_commit_callbacks(execute=False) as callbacks:
            service(opportunity, usernames)
        clear.assert_not_called()
        for callback in callbacks:
            callback()

    assert {call.args for call in clear.call_args_list} == {
        (access.user, opportunity),
        (suspended_access.user, opportunity),
    }
