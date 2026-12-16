"""Who may turn a feature flag on or off for an opportunity.

Staff with internal feature access may toggle any flag on any opportunity. Anyone else may toggle a flag only
through a rule in `CUSTOMER_RULES`, which names the flag and the access check. Both the API and the UI ask this
module, so they always agree.
"""

from collections.abc import Callable
from dataclasses import dataclass

from django.db.models import Exists, OuterRef, QuerySet

from commcare_connect.flags.flag_names import MICROPLANNING
from commcare_connect.flags.models import Flag
from commcare_connect.opportunity.models import Opportunity
from commcare_connect.program.utils import opportunities_user_is_pm_of, user_is_opportunity_pm
from commcare_connect.users.models import User
from commcare_connect.utils.permission_const import ALL_ORG_ACCESS, PRODUCT_FEATURES_ACCESS


@dataclass(frozen=True)
class ToggleableFlag:
    name: str
    # The opportunities the user may toggle it on, each annotated with `enabled`; None means any opportunity.
    opportunities: list[Opportunity] | None = None


def can_toggle(user, flag_name: str, opportunity: Opportunity) -> bool:
    if user.has_perm(PRODUCT_FEATURES_ACCESS):
        return True
    rule = CUSTOMER_RULES.get(flag_name)
    return rule is not None and rule.allows(user, opportunity)


def toggleable_flags(user) -> list[ToggleableFlag]:
    """The flags `user` may toggle, sorted by name."""
    if user.has_perm(PRODUCT_FEATURES_ACCESS):
        names = set(Flag.objects.values_list("name", flat=True)) | CUSTOMER_RULES.keys()
        return [ToggleableFlag(name) for name in sorted(names)]

    flags = []
    for name, rule in sorted(CUSTOMER_RULES.items()):
        opportunities = rule.opportunities(user)
        if opportunities is None:
            flags.append(ToggleableFlag(name))
            continue
        opportunities = list(opportunities.annotate(enabled=_flag_set_on(name)).order_by("name"))
        if opportunities:
            flags.append(ToggleableFlag(name, opportunities))
    return flags


def _flag_set_on(flag_name: str) -> Exists:
    """Annotation: whether the flag is set on each opportunity of a queryset."""
    through = Flag.opportunities.through.objects
    return Exists(through.filter(flag__name=flag_name, opportunity_id=OuterRef("pk")))


def _opportunities_managed_by(user: User) -> QuerySet[Opportunity] | None:
    # ALL_ORG_ACCESS users pass `user_is_opportunity_pm` everywhere; listing every opportunity would be useless.
    if user.has_perm(ALL_ORG_ACCESS):
        return None
    return opportunities_user_is_pm_of(user)


@dataclass(frozen=True)
class CustomerRule:
    allows: Callable[..., bool]
    # The opportunities the user may toggle the flag on, or None for any opportunity.
    opportunities: Callable[..., QuerySet[Opportunity] | None]


CUSTOMER_RULES: dict[str, CustomerRule] = {
    MICROPLANNING: CustomerRule(user_is_opportunity_pm, _opportunities_managed_by),
}
