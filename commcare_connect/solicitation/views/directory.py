"""The LLO Directory's Solicitations tab: every program manager organization's solicitations."""

from django.http import HttpResponse
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.views.generic import FormView
from waffle.mixins import WaffleSwitchMixin

from commcare_connect.flags.switch_names import SOLICITATIONS
from commcare_connect.organization.views import LLODirectoryFormMixin, LLODirectoryListView
from commcare_connect.solicitation.filters import SolicitationDirectoryFilterSet
from commcare_connect.solicitation.forms import SolicitationOrganizationForm
from commcare_connect.solicitation.models import Solicitation
from commcare_connect.solicitation.tables import SolicitationDirectoryTable


class SolicitationDirectoryListView(WaffleSwitchMixin, LLODirectoryListView):
    """Every program manager organization's solicitations, as an LLO Directory tab."""

    waffle_switch = SOLICITATIONS
    table_class = SolicitationDirectoryTable
    filterset_class = SolicitationDirectoryFilterSet
    template_name = "organization/directory/solicitation_list.html"
    tab_title = _("Solicitations")
    tab_url_name = "organization_directory:solicitations"

    def get_queryset(self):
        return Solicitation.objects.select_related("organization", "program").order_by("-date_created")


class SolicitationDirectoryCreateView(WaffleSwitchMixin, LLODirectoryFormMixin, FormView):
    """Asks which organization posts a new solicitation, then sends staff to that organization's solicitation form."""

    waffle_switch = SOLICITATIONS
    form_class = SolicitationOrganizationForm
    template_name = "organization/directory/solicitation_form.html"
    list_url_name = "organization_directory:solicitations"

    def form_valid(self, form):
        url = reverse("solicitation:create", args=[form.cleaned_data["organization"].slug])
        return HttpResponse(headers={"HX-Redirect": url})
