from django import template

from commcare_connect.solicitation.models import Solicitation

register = template.Library()


@register.filter
def has_reviews_in(user, organization):
    if not (organization and user.is_authenticated):
        return False
    return Solicitation.objects.filter(organization=organization).reviewed_by(user).exists()
