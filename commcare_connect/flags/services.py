"""Turning a feature flag on or off for one opportunity.

These don't check who is asking: callers check `flags.access.can_toggle` first.
"""

import logging

from commcare_connect.flags.access import CUSTOMER_RULES
from commcare_connect.flags.models import Flag, flag_on_for_opportunity
from commcare_connect.opportunity.models import Opportunity

logger = logging.getLogger(__name__)


class FlagNotFound(Exception):
    pass


def enable_flag(flag_name: str, opportunity: Opportunity, user):
    flag = _existing_flag(flag_name, lock=True)
    if flag is None:
        # Customers can't create flags in Admin, so a customer-toggleable flag's row is created on first use.
        flag, _ = Flag.objects.get_or_create(name=flag_name)
    flag.opportunities.add(opportunity)
    _log_change(flag_name, "enabled", opportunity, user)


def disable_flag(flag_name: str, opportunity: Opportunity, user):
    flag = _existing_flag(flag_name, lock=True)
    if flag is not None and flag.opportunities.filter(pk=opportunity.pk).exists():
        flag.opportunities.remove(opportunity)
        _log_change(flag_name, "disabled", opportunity, user)


def flag_enabled(flag_name: str, opportunity: Opportunity) -> bool:
    """Whether the flag is on for the opportunity, which `disable_flag` alone can't change when it comes from the
    program or an organization (see `flag_on_for_opportunity`). Reads the database, not waffle's cache, which can
    lag behind a change made in this request."""
    if _existing_flag(flag_name) is None:
        return False
    return Opportunity.objects.filter(flag_on_for_opportunity(flag_name), pk=opportunity.pk).exists()


def _existing_flag(flag_name: str, lock: bool = False) -> Flag | None:
    """The flag's row, or None for a customer-toggleable flag whose row hasn't been created yet.
    Raises FlagNotFound for any other missing flag.

    With lock, the row stays locked until the transaction ends, so a save from the Toggles page can't
    interleave with the change (see `FlagForm.loaded_opportunities`)."""
    flags = Flag.objects.select_for_update() if lock else Flag.objects
    flag = flags.filter(name=flag_name).first()
    if flag is None and flag_name not in CUSTOMER_RULES:
        raise FlagNotFound(flag_name)
    return flag


def _log_change(flag_name: str, change: str, opportunity: Opportunity, user):
    logger.info("flag %s %s for opportunity %s by user %s", flag_name, change, opportunity.opportunity_id, user.pk)
