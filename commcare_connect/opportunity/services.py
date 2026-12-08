from django.db import transaction
from django.utils.timezone import now
from django.utils.translation import gettext_lazy as _

from commcare_connect.opportunity.api.serializers.mobile import remove_opportunity_access_cache
from commcare_connect.opportunity.exceptions import WorkersNotFound
from commcare_connect.opportunity.models import OpportunityAccess
from commcare_connect.opportunity.tasks import send_push_notification_task
from commcare_connect.users.models import User

DEFAULT_MESSAGE_TITLE = "Notification from Connect"


def accepted_workers_queryset(opportunity):
    """The users who accepted the opportunity, suspended or not: the ones who can be sent a message about it."""
    return User.objects.filter(
        pk__in=OpportunityAccess.objects.filter(opportunity=opportunity, accepted=True).values("user_id")
    )


def message_workers(opportunity, usernames: list[str], title: str, body: str) -> None:
    """Send the workers a push notification once the transaction commits. A blank title gets the default one.

    Raises WorkersNotFound, and sends nothing, if any username is not a message recipient.
    """
    opp_worker_usernames = (
        accepted_workers_queryset(opportunity).filter(username__in=usernames).values_list("username", flat=True)
    )
    _validate_usernames_exist(
        usernames, opp_worker_usernames, _("No worker with these usernames has accepted this opportunity.")
    )
    send_push_notification_task.delay_on_commit(list(opp_worker_usernames), title or DEFAULT_MESSAGE_TITLE, body)


def suspend_workers(opportunity, usernames: list[str], reason: str = "") -> None:
    """Suspend the workers. Workers already suspended keep their suspension date and reason.

    The `suspended=False` filter runs inside the UPDATE, so concurrent calls can't overwrite each other.
    Raises WorkersNotFound, and changes nothing, if any username is not a worker on the opportunity.
    """
    _raise_if_not_workers(opportunity, usernames)
    _workers_access_qs(opportunity, usernames).filter(suspended=False).update(
        suspended=True, suspension_date=now(), suspension_reason=reason
    )
    _clear_access_caches_on_commit(opportunity, usernames)


def unsuspend_workers(opportunity, usernames: list[str]) -> None:
    """Lift the workers' suspension. Their last suspension date and reason are kept.

    Raises WorkersNotFound, and changes nothing, if any username is not a worker on the opportunity.
    """
    _raise_if_not_workers(opportunity, usernames)
    _workers_access_qs(opportunity, usernames).filter(suspended=True).update(suspended=False)
    _clear_access_caches_on_commit(opportunity, usernames)


def _raise_if_not_workers(opportunity, usernames: list[str]) -> None:
    found = _workers_access_qs(opportunity, usernames).values_list("user__username", flat=True)
    _validate_usernames_exist(usernames, found, _("No worker with these usernames exists on this opportunity."))


def _validate_usernames_exist(usernames: list[str], found, message: str) -> None:
    found = set(found)
    missing = [username for username in usernames if username not in found]
    if missing:
        raise WorkersNotFound(missing, message)


def _workers_access_qs(opportunity, usernames: list[str]):
    return OpportunityAccess.objects.filter(opportunity=opportunity, user__username__in=usernames)


def _clear_access_caches_on_commit(opportunity, usernames: list[str]) -> None:
    # The UPDATE doesn't say which rows changed, so clear every requested worker's cache. Clearing an unchanged
    # entry only means the next read reloads it.
    def clear():
        for user in User.objects.filter(username__in=usernames):
            remove_opportunity_access_cache(user, opportunity)

    transaction.on_commit(clear)
