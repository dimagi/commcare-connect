from django import template

from commcare_connect.solicitation.models import Solicitation, SolicitationApplication

register = template.Library()


@register.filter
def has_reviews_in(user, organization):
    if not (organization and user.is_authenticated):
        return False
    return Solicitation.objects.filter(organization=organization).reviewed_by(user).exists()


@register.filter
def has_applications(organization):
    """Whether the organization has applied to any solicitation, drafts included."""
    return SolicitationApplication.objects.filter(organization=organization).exists()
