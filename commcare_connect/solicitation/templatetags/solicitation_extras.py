from django import template

from commcare_connect.solicitation.models import Solicitation
from commcare_connect.solicitation.permissions import can_manage_solicitations

register = template.Library()

register.filter("can_manage_solicitations", can_manage_solicitations)


@register.filter
def has_reviews_in(user, organization):
    if not (organization and user.is_authenticated):
        return False
    return Solicitation.objects.filter(organization=organization).reviewed_by(user).exists()
