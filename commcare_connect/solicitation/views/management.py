"""Creating, publishing and closing a solicitation, and the mixins its pages share."""

from functools import partial

from django.contrib import messages
from django.contrib.messages.views import SuccessMessageMixin
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Prefetch, Q
from django.http import Http404
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.utils.translation import gettext_lazy as _
from django.views.generic import UpdateView
from django_filters.views import FilterView
from django_htmx.http import push_url
from django_tables2 import SingleTableMixin
from waffle.mixins import WaffleSwitchMixin

from commcare_connect.flags.switch_names import SOLICITATIONS
from commcare_connect.organization.decorators import org_pm_admin_or_llo_directory_access_required
from commcare_connect.solicitation.filters import SolicitationFilterSet
from commcare_connect.solicitation.forms import (
    CriterionInlineFormSet,
    QuestionInlineFormSet,
    SolicitationClosureForm,
    SolicitationForm,
    SolicitationPublishForm,
    publish_errors,
)
from commcare_connect.solicitation.models import (
    Solicitation,
    SolicitationApplication,
    SolicitationEvaluationCriterion,
    SolicitationQuestion,
)
from commcare_connect.solicitation.tables import (
    SolicitationTable,
)
from commcare_connect.solicitation.tasks import send_solicitation_invite_emails
from commcare_connect.utils.middleware import is_safe_redirect_url
from commcare_connect.utils.tables import get_validated_page_size
from commcare_connect.utils.views import HtmxModalFormMixin

STEP_LABELS = {
    "details": _("Details"),
    "criteria": _("Evaluation criteria"),
    "questions": _("Questions"),
    "publish": _("Review & publish"),
}


class FiltersAppliedMixin:
    def get_context_data(self, **kwargs):
        return super().get_context_data(
            filter_form=self.filterset.form,
            filters_applied=self._filters_applied(),
            filters_applied_count=self._filters_applied_count(),
            **kwargs,
        )

    def _filters_applied_count(self):
        form = self.filterset.form
        if not (form.is_bound and form.is_valid()):
            return 0
        return sum(bool(value) for value in form.cleaned_data.values())

    def _filters_applied(self):
        """Whether the filters narrow the list, or were refused (which empties it), going by what they cleaned to
        rather than the query string: a custom range with no dates, say, narrows nothing."""
        form = self.filterset.form
        return form.is_bound and (not form.is_valid() or any(form.cleaned_data.values()))


@method_decorator(org_pm_admin_or_llo_directory_access_required, name="dispatch")
class SolicitationListView(WaffleSwitchMixin, FiltersAppliedMixin, SingleTableMixin, FilterView):
    waffle_switch = SOLICITATIONS
    table_class = SolicitationTable
    filterset_class = SolicitationFilterSet
    template_name = "solicitation/solicitation_list.html"

    def get_paginate_by(self, table_data):
        return get_validated_page_size(self.request)

    def get_table_kwargs(self):
        """An empty list says whether the filters matched nothing or were refused, and why."""
        form = self.filterset.form
        if form.is_bound and not form.is_valid():
            reasons = " ".join(str(error) for errors in form.errors.values() for error in errors)
            return {"empty_text": _("These filters can't be applied. %(reasons)s") % {"reasons": reasons}}
        if self._filters_applied():
            return {"empty_text": _("No solicitations match these filters.")}
        return {}

    def get_queryset(self):
        return (
            Solicitation.objects.filter(organization=self.request.org)
            # distinct, since counting several relations joins them all and would multiply the counts together.
            .annotate(
                response_count=Count(
                    "applications",
                    filter=~Q(applications__status__in=SolicitationApplication.NON_RESPONSE_STATUSES),
                    distinct=True,
                ),
                invited_count=Count("invitations", distinct=True),
                reviewer_count=Count("reviewer_assignments", distinct=True),
            )
            .order_by("-date_created")
        )


class SolicitationPageMixin:
    """A page about one existing solicitation. Subclasses set title and a `solicitation` property."""

    title = None

    def get_context_data(self, **kwargs):
        org_slug = self.request.org.slug
        crumb_url = None  # closed and cancelled solicitations have no page to link to
        if self.solicitation.is_editable:
            crumb_url = reverse("solicitation:details", args=[org_slug, self.solicitation.solicitation_id])
        elif self.solicitation.is_scheduled:
            # A scheduled solicitation can't be edited; it is managed from its review page.
            crumb_url = reverse("solicitation:publish", args=[org_slug, self.solicitation.solicitation_id])
        path = [
            {"title": _("My solicitations"), "url": reverse("solicitation:list", args=[org_slug])},
            {"title": self.solicitation.title, "url": crumb_url},
            {"title": self.title, "url": self.request.path},
        ]
        return super().get_context_data(solicitation=self.solicitation, path=path, **kwargs)


@method_decorator(org_pm_admin_or_llo_directory_access_required, name="dispatch")
class EditableSolicitationMixin(WaffleSwitchMixin):
    """Looks up one of the org's solicitations that can still change; closed and cancelled ones are not found."""

    waffle_switch = SOLICITATIONS
    slug_field = "solicitation_id"
    slug_url_kwarg = "solicitation_id"

    def get_queryset(self):
        return Solicitation.objects.filter(
            organization=self.request.org, status__in=[Solicitation.Status.DRAFT, Solicitation.Status.ACTIVE]
        )


class SolicitationStatusChangeMixin:
    """Moves the solicitation to `status` when the form is saved, recording who did it."""

    status = None

    def form_valid(self, form):
        form.instance.status = self.status
        form.instance.modified_by = self.request.user.email
        return super().form_valid(form)


class SolicitationStepMixin(EditableSolicitationMixin):
    """A step of creating a solicitation: details, criteria, questions, then review and publish.

    Every step saves to the draft, so a PM can leave and come back. Once active, the criteria and
    questions are locked so applicants answer the same form.
    """

    step = None
    previous_step = None
    next_step = None

    def get_context_data(self, **kwargs):
        kwargs["path"] = [
            {"title": _("My solicitations"), "url": reverse("solicitation:list", args=[self.request.org.slug])},
            {"title": self.object.title if self.object.pk else _("New solicitation")},
        ]
        if self.previous_step:
            kwargs["previous_step_url"] = reverse(
                f"solicitation:{self.previous_step}", args=[self.request.org.slug, self.object.solicitation_id]
            )
        return super().get_context_data(
            step=self.step, step_label=STEP_LABELS[self.step], step_labels=STEP_LABELS, **kwargs
        )

    def get_success_url(self):
        if self.object.structure_locked:
            return reverse("solicitation:list", args=[self.request.org.slug])
        return reverse(f"solicitation:{self.next_step}", args=[self.request.org.slug, self.object.solicitation_id])


class SolicitationDetailsView(SuccessMessageMixin, SolicitationStepMixin, UpdateView):
    step = "details"
    next_step = "criteria"
    success_message = _("Solicitation saved.")
    form_class = SolicitationForm
    template_name = "solicitation/solicitation_step_form.html"

    def get_object(self, queryset=None):
        if self.slug_url_kwarg in self.kwargs:
            return super().get_object(queryset)
        return Solicitation()

    def get_form_kwargs(self):
        return super().get_form_kwargs() | {"organization": self.request.org, "user": self.request.user}


class SolicitationFormSetStepView(SolicitationStepMixin, UpdateView):
    """Edits the solicitation's criteria or questions as a formset; read-only once locked."""

    template_name = "solicitation/solicitation_step_form.html"

    def get_form(self, form_class=None):
        formset = super().get_form(form_class)
        if self.object.structure_locked:
            for form in formset:
                for field in form.fields.values():
                    field.disabled = True
        return formset

    def form_valid(self, formset):
        if self.object.structure_locked:
            raise PermissionDenied
        # Not super(): ModelFormMixin would replace self.object with the list formset.save() returns.
        for form in formset:
            form.instance.created_by = form.instance.created_by or self.request.user.email
            form.instance.modified_by = self.request.user.email
        formset.save()
        messages.success(self.request, _("Solicitation saved."))
        return redirect(self.get_success_url())


class SolicitationCriteriaView(SolicitationFormSetStepView):
    step = "criteria"
    previous_step = "details"
    next_step = "questions"
    form_class = CriterionInlineFormSet


class SolicitationQuestionsView(SolicitationFormSetStepView):
    step = "questions"
    previous_step = "criteria"
    next_step = "publish"
    form_class = QuestionInlineFormSet


class SolicitationPublishView(SolicitationStepMixin, UpdateView):
    """Reviews the solicitation, then publishes it now or schedules it to go live, once nothing blocks it.

    A scheduled solicitation can't be edited, so this page is where it's published now, rescheduled or moved back
    to draft.
    """

    step = "publish"
    previous_step = "questions"
    form_class = SolicitationPublishForm
    template_name = "solicitation/solicitation_publish.html"

    def get_queryset(self):
        return (
            (
                super().get_queryset()
                | Solicitation.objects.filter(organization=self.request.org, status=Solicitation.Status.SCHEDULED)
            )
            .select_related("currency", "country", "delivery_type", "program")
            .prefetch_related(
                Prefetch("criteria", queryset=SolicitationEvaluationCriterion.objects.order_by("pk")),
                Prefetch(
                    "questions", queryset=SolicitationQuestion.objects.select_related("criterion").order_by("pk")
                ),
            )
        )

    def get_context_data(self, **kwargs):
        return super().get_context_data(errors=publish_errors(self.object), **kwargs)

    def form_valid(self, form):
        form.instance.modified_by = self.request.user.email
        if form.instance.go_live_date:
            form.instance.status = Solicitation.Status.SCHEDULED
            messages.success(self.request, _("Solicitation scheduled to go live."))
        else:
            form.instance.status = Solicitation.Status.ACTIVE
            # Organizations invited while it was scheduled haven't been emailed yet. Locked so one being invited
            # right now is either saved first and listed here, or waits and then finds it live.
            Solicitation.objects.select_for_update().get(pk=self.object.pk)
            invitation_ids = list(self.object.invitations.values_list("pk", flat=True))
            transaction.on_commit(partial(send_solicitation_invite_emails, invitation_ids))
            messages.success(self.request, _("Solicitation published."))
        return super().form_valid(form)

    def get_success_url(self):
        # Only invited organizations can apply to a private solicitation, so inviting them is the next step.
        if not self.object.public:
            return reverse("solicitation:invitations", args=[self.request.org.slug, self.object.solicitation_id])
        return super().get_success_url()


class SolicitationUnscheduleView(
    SolicitationStatusChangeMixin, EditableSolicitationMixin, SuccessMessageMixin, UpdateView
):
    """Takes a scheduled solicitation back to draft before it goes live, so it can be edited again."""

    status = Solicitation.Status.DRAFT
    fields = []
    http_method_names = ["post"]
    success_message = _("Solicitation moved back to draft.")

    def get_queryset(self):
        return Solicitation.objects.filter(organization=self.request.org, status=Solicitation.Status.SCHEDULED)

    def form_valid(self, form):
        # Locked so the hourly task can't take it live between loading it and saving the draft.
        if not Solicitation.objects.select_for_update().get(pk=self.object.pk).is_scheduled:
            raise Http404
        form.instance.go_live_date = None
        return super().form_valid(form)

    def get_success_url(self):
        return reverse("solicitation:details", args=[self.request.org.slug, self.object.solicitation_id])


class BaseSolicitationClosureView(
    SolicitationStatusChangeMixin, EditableSolicitationMixin, HtmxModalFormMixin, SuccessMessageMixin, UpdateView
):
    """Ends a solicitation with a reason, after which it can't be edited or applied to.

    The form is the modal on the page it was opened from: the `next` URL when it is on this host, otherwise the
    organization's solicitation list.
    """

    form_class = SolicitationClosureForm
    template_name = "solicitation/closure_form.html"
    title = None
    hint = None

    def get(self, request, *args, **kwargs):
        if self._no_longer_available():
            return self._unavailable_response()
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        if self._no_longer_available():
            return self._unavailable_response()
        return super().post(request, *args, **kwargs)

    def get_success_url(self):
        next_url = self.request.GET.get("next")
        if is_safe_redirect_url(self.request, next_url):
            return next_url
        return reverse("solicitation:list", args=[self.request.org.slug])

    def _no_longer_available(self):
        """Whether an htmx request names one of the organization's solicitations that can't take this action."""
        solicitation_id = self.kwargs[self.slug_url_kwarg]
        return (
            self.request.htmx
            and not self.get_queryset().filter(solicitation_id=solicitation_id).exists()
            and Solicitation.objects.filter(organization=self.request.org, solicitation_id=solicitation_id).exists()
        )

    def _unavailable_response(self):
        response = TemplateResponse(self.request, self.template_name, {"view": self, "unavailable": True})
        return push_url(response, False)


class SolicitationCloseView(BaseSolicitationClosureView):
    status = Solicitation.Status.CLOSED
    title = _("Close solicitation")
    hint = _("Marks the solicitation closed before its deadline. It can't be edited or reopened afterwards.")
    success_message = _("Solicitation closed.")

    def get_queryset(self):
        # A draft was never open to applications, so there is nothing to close.
        return super().get_queryset().filter(status=Solicitation.Status.ACTIVE)


class SolicitationCancelView(BaseSolicitationClosureView):
    status = Solicitation.Status.CANCELLED
    title = _("Cancel solicitation")
    hint = _("Calls the solicitation off. A cancelled solicitation can't be edited, applied to or reopened.")
    success_message = _("Solicitation cancelled.")
