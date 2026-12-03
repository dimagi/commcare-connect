from django.db.models import Q
from waffle import get_waffle_flag_model

from commcare_connect.flags.flag_names import LEARN_LESS_OPPORTUNITIES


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
