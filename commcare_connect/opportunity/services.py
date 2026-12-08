from django.db import transaction
from django.utils.timezone import now

from commcare_connect.opportunity.api.serializers.mobile import remove_opportunity_access_cache
from commcare_connect.opportunity.models import OpportunityAccess
from commcare_connect.opportunity.tasks import send_push_notification_task
from commcare_connect.users.models import User

DEFAULT_MESSAGE_TITLE = "Notification from Connect"


def accepted_workers_queryset(opportunity):
    """The users who accepted the opportunity, suspended or not: the ones who can be sent a message about it."""
    return User.objects.filter(
        pk__in=OpportunityAccess.objects.filter(opportunity=opportunity, accepted=True).values("user_id")
    )


def message_workers(opportunity, usernames: list[str], title: str, body: str) -> list[str]:
    """Send the workers a push notification once the transaction commits. A blank title gets the default one.

    Every username must be a message recipient. If any isn't, nothing is sent and those usernames are returned,
    in the order given.
    """
    opp_worker_usernames = (
        accepted_workers_queryset(opportunity).filter(username__in=usernames).values_list("username", flat=True)
    )
    missing = _usernames_not_found(usernames, opp_worker_usernames)
    if not missing:
        send_push_notification_task.delay_on_commit(list(opp_worker_usernames), title or DEFAULT_MESSAGE_TITLE, body)
    return missing


def find_missing_workers(opportunity, usernames: list[str]) -> list[str]:
    """Return the usernames that are not workers on this opportunity, in the order given."""
    found = _workers_access_qs(opportunity, usernames).values_list("user__username", flat=True)
    return _usernames_not_found(usernames, found)


def suspend_workers(opportunity, usernames: list[str], reason: str = "") -> None:
    """Suspend the workers. Workers already suspended keep their suspension date and reason.

    The `suspended=False` filter runs inside the UPDATE, so concurrent calls can't overwrite each other.
    """
    _workers_access_qs(opportunity, usernames).filter(suspended=False).update(
        suspended=True, suspension_date=now(), suspension_reason=reason
    )
    _clear_access_caches_on_commit(opportunity, usernames)


def unsuspend_workers(opportunity, usernames: list[str]) -> None:
    """Lift the workers' suspension. Their last suspension date and reason are kept."""
    _workers_access_qs(opportunity, usernames).filter(suspended=True).update(suspended=False)
    _clear_access_caches_on_commit(opportunity, usernames)


def _usernames_not_found(usernames: list[str], found) -> list[str]:
    found = set(found)
    return [username for username in usernames if username not in found]


def _workers_access_qs(opportunity, usernames: list[str]):
    return OpportunityAccess.objects.filter(opportunity=opportunity, user__username__in=usernames)


def _clear_access_caches_on_commit(opportunity, usernames: list[str]) -> None:
    # The UPDATE doesn't say which rows changed, so clear every requested worker's cache. Clearing an unchanged
    # entry only means the next read reloads it.
    def clear():
        for user in User.objects.filter(username__in=usernames):
            remove_opportunity_access_cache(user, opportunity)

    transaction.on_commit(clear)
