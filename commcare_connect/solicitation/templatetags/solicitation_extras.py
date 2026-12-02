from django import template

from commcare_connect.solicitation.models import Solicitation
from commcare_connect.solicitation.tables import RECOMMENDATION_BADGE_CLASSES

register = template.Library()


@register.filter
def has_reviews_in(user, organization):
    if not (organization and user.is_authenticated):
        return False
    return Solicitation.objects.filter(organization=organization).reviewed_by(user).exists()


@register.filter
def recommendation_badge_class(recommendation):
    return RECOMMENDATION_BADGE_CLASSES.get(recommendation, "label")
