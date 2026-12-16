"""The applications an organization's solicitations received."""

from functools import partial

from django.contrib import messages
from django.db import transaction
from django.http import HttpResponseBadRequest
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.utils.timezone import now
from django.utils.translation import gettext_lazy as _
from django.views.generic import FormView
from django_filters.views import FilterView
from django_tables2 import SingleTableMixin
from waffle.mixins import WaffleSwitchMixin

from commcare_connect.flags.switch_names import SOLICITATIONS
from commcare_connect.organization.decorators import org_pm_admin_or_llo_directory_access_required
from commcare_connect.solicitation.filters import ReceivedApplicationFilterSet
from commcare_connect.solicitation.forms import SelectedApplicationsForm
from commcare_connect.solicitation.models import SolicitationApplication
from commcare_connect.solicitation.tables import SolicitationApplicationTable
from commcare_connect.solicitation.tasks import send_application_emails
from commcare_connect.solicitation.views.management import FiltersAppliedMixin
from commcare_connect.utils.tables import get_validated_page_size


@method_decorator(org_pm_admin_or_llo_directory_access_required, name="dispatch")
class ReceivedApplicationsView(WaffleSwitchMixin, FiltersAppliedMixin, SingleTableMixin, FilterView):
    """Lists the applications to all of the organization's solicitations, those under review first, with their average
    score, recommendations and review progress."""

    waffle_switch = SOLICITATIONS
    table_class = SolicitationApplicationTable
    filterset_class = ReceivedApplicationFilterSet
    template_name = "solicitation/received_applications.html"

    def get_queryset(self):
        return (
            SolicitationApplication.objects.responses()
            .filter(solicitation__organization=self.request.org)
            .with_review_summary()
            .select_related("solicitation", "organization")
            .under_review_first()
        )

    def get_paginate_by(self, table_data):
        return get_validated_page_size(self.request)


@method_decorator(org_pm_admin_or_llo_directory_access_required, name="dispatch")
class ApplicationBulkActionView(WaffleSwitchMixin, FormView):
    waffle_switch = SOLICITATIONS
    form_class = SelectedApplicationsForm
    http_method_names = ["post"]
    changes = None
    email = None
    done_message = None

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        form.fields["ids"].queryset = SolicitationApplication.objects.filter(
            solicitation__organization=self.request.org, status=SolicitationApplication.Status.UNDER_REVIEW
        )
        return form

    def form_valid(self, form):
        # Locked, so a second PM acting on the same applications at once neither changes nor emails them again.
        to_change = form.cleaned_data["ids"].exclude(**self.changes).select_for_update(of=("self",))
        ids = list(to_change.values_list("pk", flat=True))
        SolicitationApplication.objects.filter(pk__in=ids).update(
            **self.changes, modified_by=self.request.user.email, date_modified=now()
        )
        transaction.on_commit(partial(send_application_emails, ids, self.email))
        messages.success(self.request, self.done_message % {"count": len(ids)})
        return redirect(
            self.request.htmx.current_url_abs_path
            or reverse("received_applications:list", args=[self.request.org.slug])
        )

    def form_invalid(self, form):
        return HttpResponseBadRequest()


class ApplicationShortlistView(ApplicationBulkActionView):
    changes = {"shortlisted": True}
    email = "shortlisted"
    done_message = _("Shortlisted %(count)d application(s).")


class ApplicationUnshortlistView(ApplicationBulkActionView):
    changes = {"shortlisted": False}
    email = "unshortlisted"
    done_message = _("Removed %(count)d application(s) from the shortlist.")


class ApplicationRejectView(ApplicationBulkActionView):
    changes = {"status": SolicitationApplication.Status.REJECTED}
    email = "rejected"
    done_message = _("Rejected %(count)d application(s).")
