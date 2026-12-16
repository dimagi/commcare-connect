"""An applying organization's own applications. Only its admins can open them, since only they can apply."""

from django.contrib import messages
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.utils.translation import gettext_lazy as _
from django.views import View
from django.views.generic import DetailView
from django_filters.views import FilterView
from django_tables2 import SingleTableMixin
from waffle.mixins import WaffleSwitchMixin

from commcare_connect.flags.switch_names import SOLICITATIONS
from commcare_connect.organization.decorators import org_admin_access_required
from commcare_connect.solicitation.filters import MyApplicationFilterSet
from commcare_connect.solicitation.models import SolicitationApplication
from commcare_connect.solicitation.services import ApplicationNotWithdrawable, withdraw_application
from commcare_connect.solicitation.tables import MyApplicationTable
from commcare_connect.solicitation.views.management import FiltersAppliedMixin
from commcare_connect.utils.file import stored_file_response
from commcare_connect.utils.security_log import log_denied_as_not_found
from commcare_connect.utils.tables import get_validated_page_size


@method_decorator(org_admin_access_required, name="dispatch")
class MyApplicationsView(WaffleSwitchMixin, FiltersAppliedMixin, SingleTableMixin, FilterView):
    """Lists the organization's applications, drafts included, with their status."""

    waffle_switch = SOLICITATIONS
    table_class = MyApplicationTable
    filterset_class = MyApplicationFilterSet
    template_name = "solicitation/my_applications.html"

    def get_queryset(self):
        return (
            SolicitationApplication.objects.filter(organization=self.request.org)
            .select_related("solicitation", "organization")
            .drafts_first()
        )

    def get_paginate_by(self, table_data):
        return get_validated_page_size(self.request)


@method_decorator(org_admin_access_required, name="dispatch")
class MyApplicationDetailView(WaffleSwitchMixin, DetailView):
    """One of the organization's applications: its status, the solicitation and the answers. A draft can be
    continued and a sent application withdrawn from here."""

    waffle_switch = SOLICITATIONS
    template_name = "solicitation/my_application_detail.html"
    context_object_name = "application"

    def get_object(self, queryset=None):
        return get_own_application(self.request, application_id=self.kwargs["application_id"])

    def get_context_data(self, **kwargs):
        path = [
            {"title": _("My applications"), "url": reverse("my_applications:list", args=[self.request.org.slug])},
            {"title": self.object.solicitation.title, "url": self.request.path},
        ]
        return super().get_context_data(solicitation=self.object.solicitation, path=path, **kwargs)


@method_decorator(org_admin_access_required, name="dispatch")
class MyApplicationWithdrawView(WaffleSwitchMixin, View):
    """Withdraws a sent application that hasn't been decided yet. Allowed after the deadline too."""

    waffle_switch = SOLICITATIONS
    http_method_names = ["post"]

    def post(self, request, org_slug, application_id):
        application = get_own_application(request, application_id=application_id)
        try:
            withdraw_application(application=application, user=request.user)
        except ApplicationNotWithdrawable:
            return HttpResponseBadRequest()
        messages.success(request, _("Application withdrawn."))
        return redirect(application.applicant_url)


@method_decorator(org_admin_access_required, name="dispatch")
class MyApplicationAnswerFileView(WaffleSwitchMixin, View):
    """Downloads a file uploaded as an answer, for admins of the organization that applied."""

    waffle_switch = SOLICITATIONS

    def get(self, request, org_slug, application_id, answer_id):
        application = get_own_application(request, application_id=application_id)
        answer = application.answers.filter(pk=answer_id).first()
        if answer is None or not answer.file:
            log_denied_as_not_found()
            raise Http404()
        return stored_file_response(answer.file, filename=answer.file_name)


def get_own_application(request, *, application_id):
    """The application with `application_id` if `request.org` sent it, else 404: another organization's
    applications look the same as ones that don't exist."""
    application = (
        SolicitationApplication.objects.select_related("solicitation__organization", "organization")
        .filter(organization=request.org, application_id=application_id)
        .first()
    )
    if application is None:
        log_denied_as_not_found()
        raise Http404()
    return application
