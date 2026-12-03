from django.db.models import Q
from waffle import get_waffle_flag_model

from commcare_connect.flags.flag_names import LEARN_LESS_OPPORTUNITIES


def learn_less_enabled(user, program, opportunity=None):
    """Whether `user` may set up an opportunity in `program` (or `opportunity` itself) without a Learn app.

    The flag can be on for the user, the opportunity, its program or the program's organization. This can't use
    `flag_is_active(request, ...)`: the create page has no `request.opportunity`, and `Flag.is_active` only reaches a
    program through it.
    """
    flag = get_waffle_flag_model().get(LEARN_LESS_OPPORTUNITIES)
    if flag.pk is None:  # no flag row; waffle's user check would read its M2Ms
        return False
    if flag.is_active_for_user(user):
        return True
    targets = (opportunity, program, program.organization)
    return any(flag.is_active_for(target) for target in targets if target is not None)


def phone_visible(queryset):
    """Drop learn-less opportunities the flag doesn't cover from `queryset`, for the phone's opportunity list.

    A learn-less opportunity is kept when the flag is on for everyone, or for the opportunity, its program or the
    program's organization. Users on the flag don't count: the phone's user is a worker, and the flag's user list is
    for Program Managers testing the create form. Opportunities with a Learn app are always kept.
    """
    flag = get_waffle_flag_model().get(LEARN_LESS_OPPORTUNITIES)
    if flag.pk is None:
        return queryset.filter(learn_app__isnull=False)
    if flag.everyone:
        return queryset
    return queryset.filter(
        Q(learn_app__isnull=False)
        | Q(pk__in=flag.opportunities.values("pk"))
        | Q(program__in=flag.programs.values("pk"))
        | Q(program__organization__in=flag.organizations.values("pk"))
    )
