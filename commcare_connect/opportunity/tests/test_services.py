from datetime import timedelta
from unittest import mock

import pytest
from django.utils.timezone import now

from commcare_connect.opportunity.exceptions import WorkersNotFound
from commcare_connect.opportunity.services import (
    DEFAULT_MESSAGE_TITLE,
    accepted_workers_queryset,
    message_workers,
    suspend_workers,
    unsuspend_workers,
)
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


@pytest.mark.parametrize("service", [suspend_workers, unsuspend_workers])
def test_unknown_worker_raises_and_changes_nothing(opportunity, access, suspended_access, service):
    other = OpportunityAccessFactory(opportunity=OpportunityFactory())
    usernames = ["nobody", access.user.username, suspended_access.user.username, other.user.username]

    with pytest.raises(WorkersNotFound) as raised:
        service(opportunity, usernames)

    assert raised.value.usernames == ["nobody", other.user.username]
    access.refresh_from_db()
    suspended_access.refresh_from_db()
    assert (access.suspended, suspended_access.suspended) == (False, True)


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


def test_accepted_workers_queryset(opportunity):
    accepted = OpportunityAccessFactory(opportunity=opportunity, accepted=True)
    suspended = OpportunityAccessFactory(opportunity=opportunity, accepted=True, suspended=True)
    OpportunityAccessFactory(opportunity=opportunity, accepted=False)
    OpportunityAccessFactory(opportunity=OpportunityFactory(), accepted=True)

    assert set(accepted_workers_queryset(opportunity)) == {accepted.user, suspended.user}


@pytest.fixture
def push_notification_task():
    with mock.patch("commcare_connect.opportunity.services.send_push_notification_task") as task:
        yield task.delay_on_commit


@pytest.mark.parametrize("title, sent_title", [("Hi", "Hi"), ("", DEFAULT_MESSAGE_TITLE)])
def test_message_workers_sends_to_recipients(opportunity, push_notification_task, title, sent_title):
    first, second = OpportunityAccessFactory.create_batch(2, opportunity=opportunity, accepted=True)

    message_workers(opportunity, [first.user.username, second.user.username], title, "Body")

    usernames, sent, body = push_notification_task.call_args.args
    assert set(usernames) == {first.user.username, second.user.username}
    assert (sent, body) == (sent_title, "Body")


def test_message_workers_raises_if_any_username_is_not_a_recipient(opportunity, push_notification_task):
    accepted = OpportunityAccessFactory(opportunity=opportunity, accepted=True)
    not_accepted = OpportunityAccessFactory(opportunity=opportunity, accepted=False)
    usernames = [not_accepted.user.username, accepted.user.username, "nobody"]

    with pytest.raises(WorkersNotFound) as raised:
        message_workers(opportunity, usernames, "Hi", "Body")

    assert raised.value.usernames == [not_accepted.user.username, "nobody"]
    push_notification_task.assert_not_called()


def test_message_workers_dispatches_after_commit(opportunity, django_capture_on_commit_callbacks):
    access = OpportunityAccessFactory(opportunity=opportunity, accepted=True)
    with mock.patch("commcare_connect.opportunity.tasks.send_push_notification_task.delay") as delay:
        with django_capture_on_commit_callbacks(execute=False) as callbacks:
            message_workers(opportunity, [access.user.username], "Hi", "Body")
        delay.assert_not_called()
        for callback in callbacks:
            callback()

    delay.assert_called_once_with([access.user.username], "Hi", "Body")
