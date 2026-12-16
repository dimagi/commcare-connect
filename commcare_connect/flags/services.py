"""Services that change feature flags. Other apps write flags only through these
(see docs/code-organization.md). They don't check who is asking: callers do that first."""

from commcare_connect.flags.models import Flag
from commcare_connect.opportunity.models import Opportunity


def add_opportunity_to_flag(flag_name: str, opportunity: Opportunity) -> bool:
    """Turn the flag on for the opportunity, creating the flag if it doesn't exist yet. Returns whether anything
    changed."""
    flag = _locked_flag(flag_name)
    if flag is None:
        # Another request may create it at the same moment, so lock whichever row exists afterwards.
        Flag.objects.get_or_create(name=flag_name)
        flag = _locked_flag(flag_name)
    if flag.opportunities.filter(pk=opportunity.pk).exists():
        return False
    flag.opportunities.add(opportunity)
    return True


def remove_opportunity_from_flag(flag_name: str, opportunity: Opportunity) -> bool:
    """Turn the flag off for the opportunity itself. Returns whether anything changed."""
    flag = _locked_flag(flag_name)
    if flag is None or not flag.opportunities.filter(pk=opportunity.pk).exists():
        return False
    flag.opportunities.remove(opportunity)
    return True


def _locked_flag(flag_name: str) -> Flag | None:
    # Locked until the transaction ends, so a save from the Toggles page can't interleave with the change
    # (see `FlagForm.loaded_opportunities`).
    return Flag.objects.select_for_update().filter(name=flag_name).first()
