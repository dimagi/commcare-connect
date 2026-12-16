"""Services that change feature flags. Other apps write flags only through these
(see docs/code-organization.md). They don't check who is asking: callers do that first."""

from commcare_connect.flags.models import Flag
from commcare_connect.opportunity.models import Opportunity


def add_opportunity_to_flag(flag_name: str, opportunity: Opportunity):
    """Turn the flag on for the opportunity, creating the flag if it doesn't exist yet. Does nothing if it is
    already on for it."""
    flag = _locked_flag(flag_name)
    if flag is None:
        # Another request may create it at the same moment, so lock whichever row exists afterwards.
        Flag.objects.get_or_create(name=flag_name)
        flag = _locked_flag(flag_name)
    flag.opportunities.add(opportunity)


def remove_opportunity_from_flag(flag_name: str, opportunity: Opportunity):
    """Turn the flag off for the opportunity itself. Does nothing if it isn't on for it."""
    flag = _locked_flag(flag_name)
    if flag is not None:
        flag.opportunities.remove(opportunity)


def _locked_flag(flag_name: str) -> Flag | None:
    # Locked until the transaction ends, so a save from the Toggles page can't interleave with the change
    # (see `FlagForm.loaded_opportunities`).
    return Flag.objects.select_for_update().filter(name=flag_name).first()
