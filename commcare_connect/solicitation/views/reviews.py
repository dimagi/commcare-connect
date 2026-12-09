"""The solicitations the signed-in user reviews."""

from django.utils.decorators import method_decorator
from django_tables2 import SingleTableView
from waffle.mixins import WaffleSwitchMixin

from commcare_connect.flags.switch_names import SOLICITATIONS
from commcare_connect.organization.decorators import org_view_access_required
from commcare_connect.solicitation.models import Solicitation
from commcare_connect.solicitation.tables import SolicitationReviewsTable
from commcare_connect.utils.tables import get_validated_page_size


@method_decorator(org_view_access_required, name="dispatch")
class MyReviewsView(WaffleSwitchMixin, SingleTableView):
    waffle_switch = SOLICITATIONS
    table_class = SolicitationReviewsTable
    template_name = "solicitation/my_reviews.html"

    def get_queryset(self):
        return (
            Solicitation.objects.filter(organization=self.request.org)
            .reviewed_by(self.request.user)
            .order_by("application_deadline", "pk")
        )

    def get_paginate_by(self, table_data):
        return get_validated_page_size(self.request)
