"""The interventions an organization has delivered: the delivery types of the programs whose opportunities it ran."""

from django.contrib.postgres.expressions import ArraySubquery
from django.db.models import Exists, OuterRef

from commcare_connect.opportunity.models import Opportunity


def with_interventions(organizations):
    """``organizations``, each with ``interventions``: the names of the delivery types it delivered, sorted."""
    names = (
        _delivered_opportunities()
        .order_by("program__delivery_type__name")
        .values("program__delivery_type__name")
        .distinct()
    )
    return organizations.annotate(interventions=ArraySubquery(names))


def delivered_any(delivery_types):
    """An expression that is true for organizations that delivered any of ``delivery_types``."""
    return Exists(_delivered_opportunities().filter(program__delivery_type__in=delivery_types))


def _delivered_opportunities():
    """The opportunities run by the organization being annotated or filtered."""
    return Opportunity.objects.filter(organization=OuterRef("pk"))
