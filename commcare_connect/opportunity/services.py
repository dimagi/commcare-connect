from django.db import transaction
from django.utils.timezone import now

from commcare_connect.opportunity.api.serializers.mobile import remove_opportunity_access_cache
from commcare_connect.opportunity.models import OpportunityAccess
from commcare_connect.users.models import User


def find_missing_workers(opportunity, usernames: list[str]) -> list[str]:
    """Return the usernames that are not workers on this opportunity, in the order given."""
    found = _workers(opportunity, usernames).values_list("user__username", flat=True)
    return _usernames_not_found(usernames, found)


def suspend_workers(opportunity, usernames: list[str], reason: str = "") -> None:
    """Suspend the workers. Workers already suspended keep their suspension date and reason.

    The `suspended=False` filter runs inside the UPDATE, so concurrent calls can't overwrite each other.
    """
    _workers(opportunity, usernames).filter(suspended=False).update(
        suspended=True, suspension_date=now(), suspension_reason=reason
    )
    _clear_access_caches_on_commit(opportunity, usernames)


def unsuspend_workers(opportunity, usernames: list[str]) -> None:
    """Lift the workers' suspension. Their last suspension date and reason are kept."""
    _workers(opportunity, usernames).filter(suspended=True).update(suspended=False)
    _clear_access_caches_on_commit(opportunity, usernames)


def _usernames_not_found(usernames: list[str], found) -> list[str]:
    found = set(found)
    return [username for username in usernames if username not in found]


def _workers(opportunity, usernames: list[str]):
    return OpportunityAccess.objects.filter(opportunity=opportunity, user__username__in=usernames)


def _clear_access_caches_on_commit(opportunity, usernames: list[str]) -> None:
    # The UPDATE doesn't say which rows changed, so clear every requested worker's cache. Clearing an unchanged
    # entry only means the next read reloads it.
    def clear():
        for user in User.objects.filter(username__in=usernames):
            remove_opportunity_access_cache(user, opportunity)

    transaction.on_commit(clear)
