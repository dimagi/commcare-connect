from functools import cached_property, partial
from pathlib import Path

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.messages.views import SuccessMessageMixin
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Prefetch, Q
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.utils.formats import date_format
from django.utils.timezone import localtime
from django.utils.translation import gettext_lazy as _
from django.views import View
from django.views.generic import DetailView, FormView, UpdateView
from django_filters.views import FilterView
from django_tables2 import SingleTableMixin, SingleTableView
from waffle.mixins import WaffleSwitchMixin

from commcare_connect.flags.switch_names import SOLICITATIONS
from commcare_connect.organization.decorators import org_pm_required
from commcare_connect.solicitation.filters import MarketplaceFilterSet, ReceivedApplicationFilterSet
from commcare_connect.solicitation.forms import (
    ApplicationReviewForm,
    CriterionInlineFormSet,
    QuestionInlineFormSet,
    SelectedParticipantsForm,
    SolicitationClosureForm,
    SolicitationForm,
    SolicitationInvitationForm,
    SolicitationPublishForm,
    SolicitationReviewerForm,
    publish_errors,
)
from commcare_connect.solicitation.models import (
    Solicitation,
    SolicitationApplication,
    SolicitationAttachment,
    SolicitationCriterionScore,
    SolicitationEvaluationCriterion,
    SolicitationInvitation,
    SolicitationQuestion,
    SolicitationReviewer,
)
from commcare_connect.solicitation.services import (
    ApplicationNotReviewable,
    ReviewAlreadySubmitted,
    pick_up_application,
    save_review,
)
from commcare_connect.solicitation.tables import (
    MyReviewsTable,
    ReviewerApplicationTable,
    SolicitationApplicationTable,
    SolicitationInvitationTable,
    SolicitationReviewerTable,
    SolicitationTable,
)
from commcare_connect.solicitation.tasks import send_reviewer_assignment_emails, send_solicitation_invite_emails
from commcare_connect.utils.file import stored_file_response
from commcare_connect.utils.tables import get_validated_page_size
from commcare_connect.utils.views import HtmxModalFormMixin

STEP_LABELS = {
    "details": _("Details"),
    "criteria": _("Evaluation criteria"),
    "questions": _("Questions"),
    "publish": _("Review & publish"),
}


@method_decorator(org_pm_required, name="dispatch")
class SolicitationListView(WaffleSwitchMixin, SingleTableView):
    waffle_switch = SOLICITATIONS
    table_class = SolicitationTable
    template_name = "solicitation/solicitation_list.html"

    def get_paginate_by(self, table_data):
        return get_validated_page_size(self.request)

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


class FiltersAppliedMixin:
    """Adds `filters_applied` to a FilterView's context, so the page can offer to clear them."""

    def get_context_data(self, **kwargs):
        return super().get_context_data(filters_applied=self._filters_applied(), **kwargs)

    def _filters_applied(self):
        """Whether the filters narrow the list, or were refused (which empties it), going by what they cleaned to
        rather than the query string: a custom range with no dates, say, narrows nothing."""
        form = self.filterset.form
        return form.is_bound and (not form.is_valid() or any(form.cleaned_data.values()))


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


@method_decorator(org_pm_required, name="dispatch")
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

    The form is the modal on the list page.
    """

    form_class = SolicitationClosureForm
    template_name = "solicitation/closure_form.html"
    title = None
    hint = None

    def get_success_url(self):
        return reverse("solicitation:list", args=[self.request.org.slug])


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


@method_decorator(org_pm_required, name="dispatch")
class SolicitationParticipantsMixin(WaffleSwitchMixin):
    """Who takes part in one of the org's solicitations, as a PM manages them: invited orgs or reviewers."""

    waffle_switch = SOLICITATIONS
    url_name = None  # the page listing the participants; its delete endpoint is named delete_<url_name>
    participant_model = None  # SolicitationInvitation or SolicitationReviewer
    solicitations = None  # the solicitations whose participants can be managed

    @cached_property
    def solicitation(self):
        return get_object_or_404(
            self.solicitations, organization=self.request.org, solicitation_id=self.kwargs["solicitation_id"]
        )

    def get_participants(self):
        return self.participant_model.objects.filter(solicitation=self.solicitation)

    def get_success_url(self):
        return self.solicitation_url(self.url_name)

    def solicitation_url(self, url_name):
        return reverse(f"solicitation:{url_name}", args=[self.request.org.slug, self.solicitation.solicitation_id])


class SolicitationParticipantsView(SolicitationParticipantsMixin, SolicitationPageMixin, SingleTableMixin, FormView):
    """Lists a solicitation's participants and adds more through the form in the page's modal.

    The wording a subclass sets is read by the template as `view.<name>`.
    """

    template_name = "solicitation/solicitation_participants.html"
    title = None
    hint = None
    scheduled_note = None
    add_title = None
    add_submit = None
    added_message = None
    remove_title = None
    remove_message = None  # __count__ stands for the number of selected participants
    send_emails = None  # called with the new participants' ids once they are committed

    def get_form_kwargs(self):
        return super().get_form_kwargs() | {"solicitation": self.solicitation}

    def get_paginate_by(self, table_data):
        return get_validated_page_size(self.request)

    def get_context_data(self, **kwargs):
        return super().get_context_data(delete_url=self.solicitation_url(f"delete_{self.url_name}"), **kwargs)

    def form_valid(self, form):
        participants = form.new_participants()
        for participant in participants:
            participant.solicitation = self.solicitation
            participant.invited_by = self.request.user
            participant.created_by = participant.modified_by = self.request.user.email
        self.participant_model.objects.bulk_create(participants)
        transaction.on_commit(partial(self.send_emails, [participant.pk for participant in participants]))
        messages.success(self.request, self.added_message % {"count": len(participants)})
        return redirect(self.get_success_url())


class SolicitationParticipantsDeleteView(SolicitationParticipantsMixin, FormView):
    """Removes the participants selected in the table."""

    form_class = SelectedParticipantsForm
    http_method_names = ["post"]
    removed_message = None

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        # Limited to this solicitation's participants, so a posted id from any other solicitation fails validation.
        form.fields["ids"].queryset = self.get_participants()
        return form

    def form_valid(self, form):
        count, _deleted = form.cleaned_data["ids"].delete()
        messages.success(self.request, self.removed_message % {"count": count})
        return redirect(self.get_success_url())

    def form_invalid(self, form):
        return HttpResponseBadRequest()


class InvitationsMixin(SolicitationParticipantsMixin):
    url_name = "invitations"
    participant_model = SolicitationInvitation
    # Organizations can be invited from when a solicitation is scheduled or published until it closes.
    solicitations = Solicitation.objects.filter(status__in=[Solicitation.Status.SCHEDULED, Solicitation.Status.ACTIVE])


class SolicitationInvitationsView(InvitationsMixin, SolicitationParticipantsView):
    form_class = SolicitationInvitationForm
    table_class = SolicitationInvitationTable
    title = _("Invited organizations")
    add_title = _("Invite organizations")
    add_submit = _("Invite")
    remove_title = _("Remove invitations")
    remove_message = _("Remove __count__ invitation(s)? Those organizations will no longer be able to apply.")

    @property
    def hint(self):
        if self.solicitation.public:
            hint = _(
                "This solicitation is public: any organization can apply, and invited organizations' members "
                "get an email asking them to."
            )
        else:
            hint = _(
                "This solicitation is private: only invited organizations can apply. Each invited organization's "
                "members get an email."
            )
        return hint

    @property
    def scheduled_note(self):
        if not self.solicitation.is_scheduled:
            return None
        go_live = date_format(localtime(self.solicitation.go_live_date), "d M Y, H:i T")
        return _("It goes live on %(date)s, so the emails go out then.") % {"date": go_live}

    def form_valid(self, form):
        # Locked before the invitations are saved, so the solicitation can't go live in between and miss them.
        locked = Solicitation.objects.select_for_update().get(pk=self.solicitation.pk)
        self.solicitation_is_live = locked.status == Solicitation.Status.ACTIVE
        return super().form_valid(form)

    def send_emails(self, invitation_ids):
        # Until the solicitation goes live, update_solicitation_statuses holds them back and sends them then.
        if self.solicitation_is_live:
            send_solicitation_invite_emails(invitation_ids)

    @property
    def added_message(self):
        if self.solicitation_is_live:
            return _("Invited %(count)d organization(s).")
        return _("Invited %(count)d organization(s). They'll be emailed when the solicitation goes live.")

    def get_table_data(self):
        return self.get_participants().select_related("organization", "invited_by").order_by("organization__name")


class SolicitationInvitationDeleteView(InvitationsMixin, SolicitationParticipantsDeleteView):
    removed_message = _("Removed %(count)d invitation(s).")


class ReviewersMixin(SolicitationParticipantsMixin):
    url_name = "reviewers"
    participant_model = SolicitationReviewer
    # Reviewers are lined up while drafting and keep scoring after the solicitation closes, so only
    # a cancelled solicitation has no use for them.
    solicitations = Solicitation.objects.exclude(status=Solicitation.Status.CANCELLED)


class SolicitationReviewersView(ReviewersMixin, SolicitationParticipantsView):
    form_class = SolicitationReviewerForm
    table_class = SolicitationReviewerTable
    title = _("Review Team")
    hint = _(
        "Reviewers score this solicitation's applications; observers can only read the scores. "
        "Each person added gets an email."
    )
    add_title = _("Add team members")
    add_submit = _("Add")
    added_message = _("Added %(count)d team member(s).")
    remove_title = _("Remove team members")
    remove_message = _("Remove __count__ team member(s)? They will lose access to this solicitation's applications.")
    send_emails = staticmethod(send_reviewer_assignment_emails)

    def get_table_data(self):
        return self.get_participants().select_related("user", "invited_by").order_by("user__name", "user__email")


class SolicitationReviewerDeleteView(ReviewersMixin, SolicitationParticipantsDeleteView):
    removed_message = _("Removed %(count)d team member(s).")


@method_decorator(org_pm_required, name="dispatch")
class ReceivedApplicationsView(WaffleSwitchMixin, FiltersAppliedMixin, SingleTableMixin, FilterView):
    """Lists the applications to all of the organization's solicitations, newest first, with their average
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
            .newest_first()
        )

    def get_paginate_by(self, table_data):
        return get_validated_page_size(self.request)


class PageSizeMixin:
    def get_paginate_by(self, table_data):
        return get_validated_page_size(self.request)


class MyReviewsView(LoginRequiredMixin, WaffleSwitchMixin, PageSizeMixin, SingleTableView):
    waffle_switch = SOLICITATIONS
    table_class = MyReviewsTable
    template_name = "solicitation/my_reviews.html"

    def get_queryset(self):
        return (
            Solicitation.objects.filter(organization=self.request.org)
            .reviewed_by(self.request.user)
            .order_by("application_deadline", "pk")
        )


class SolicitationReviewMixin(LoginRequiredMixin, WaffleSwitchMixin):
    waffle_switch = SOLICITATIONS

    @cached_property
    def solicitation(self):
        return get_object_or_404(
            Solicitation.objects.filter(organization=self.request.org).reviewed_by(self.request.user),
            solicitation_id=self.kwargs["solicitation_id"],
        )

    @property
    def can_score(self):
        return self.solicitation.review_role == SolicitationReviewer.Role.REVIEWER

    @cached_property
    def application(self):
        return get_object_or_404(
            self.solicitation.applications.responses().select_related("organization"),
            application_id=self.kwargs["application_id"],
        )

    def breadcrumbs(self, *crumbs):
        org_slug = self.request.org.slug
        applications_url = reverse(
            "solicitation_reviews:applications", args=[org_slug, self.solicitation.solicitation_id]
        )
        return [
            {"title": _("My reviews"), "url": reverse("solicitation_reviews:list", args=[org_slug])},
            {"title": self.solicitation.title, "url": applications_url},
            *crumbs,
        ]


class ReviewApplicationListView(SolicitationReviewMixin, PageSizeMixin, SingleTableView):
    table_class = ReviewerApplicationTable
    template_name = "solicitation/review_applications.html"

    def get_queryset(self):
        return (
            self.solicitation.applications.responses()
            .with_review_by(self.request.user)
            .select_related("organization")
            .newest_first()
        )

    def get_table_kwargs(self):
        return {} if self.can_score else {"exclude": ("my_review", "my_score")}

    def get_context_data(self, **kwargs):
        return super().get_context_data(solicitation=self.solicitation, path=self.breadcrumbs(), **kwargs)


class ApplicationReviewView(SolicitationReviewMixin, FormView):
    form_class = ApplicationReviewForm
    template_name = "solicitation/application_review.html"

    @cached_property
    def review(self):
        return self.application.reviews.filter(reviewer=self.request.user).prefetch_related(_scores_in_order()).first()

    @property
    def has_submitted_review(self):
        return bool(self.review and self.review.submitted_date)

    @property
    def can_edit_review(self):
        return (
            self.can_score
            and self.application.status == SolicitationApplication.Status.UNDER_REVIEW
            and not self.has_submitted_review
        )

    @property
    def can_see_team_reviews(self):
        return not self.can_score or not self.solicitation.hide_scores_until_submit or self.has_submitted_review

    def post(self, request, *args, **kwargs):
        if not self.can_score:
            raise PermissionDenied()
        return super().post(request, *args, **kwargs)

    def get_form_kwargs(self):
        return super().get_form_kwargs() | {
            "criteria": self.solicitation.criteria.order_by("display_order", "pk"),
            "review": self.review,
            "submit": "submit" in self.request.POST,
        }

    def form_valid(self, form):
        submit = form.submit
        try:
            save_review(
                application=self.application,
                reviewer=self.request.user,
                scores=form.scores(),
                recommendation=form.cleaned_data["recommendation"],
                notes=form.cleaned_data["notes"],
                tags=form.cleaned_data["tags"],
                submit=submit,
            )
        except ApplicationNotReviewable:
            messages.error(self.request, _("This application isn't under review, so its reviews can't change."))
        except ReviewAlreadySubmitted:
            messages.error(self.request, _("You already submitted your review, so it can't change."))
        else:
            messages.success(self.request, _("Review submitted.") if submit else _("Review saved as a draft."))
        return redirect(self.request.path)

    def get_context_data(self, **kwargs):
        answers = {answer.question_id: answer for answer in self.application.answers.all()}
        questions = self.solicitation.questions.order_by("display_order", "pk")
        return super().get_context_data(
            solicitation=self.solicitation,
            application=self.application,
            review=self.review,
            answered_questions=[(question, answers.get(question.pk)) for question in questions],
            team_reviews=self._team_reviews() if self.can_see_team_reviews else None,
            path=self.breadcrumbs({"title": self.application.organization.name, "url": self.request.path}),
            **kwargs,
        )

    def _team_reviews(self):
        return (
            self.application.reviews.filter(submitted_date__isnull=False)
            .exclude(reviewer=self.request.user)
            .select_related("reviewer")
            .prefetch_related(_scores_in_order())
            .order_by("submitted_date")
        )


def _scores_in_order():
    scores = SolicitationCriterionScore.objects.select_related("criterion").order_by(
        "criterion__display_order", "criterion__pk"
    )
    return Prefetch("criterion_scores", queryset=scores)


class ApplicationPickUpView(SolicitationReviewMixin, View):
    http_method_names = ["post"]

    def post(self, request, *args, **kwargs):
        if not self.can_score:
            raise PermissionDenied()
        try:
            pick_up_application(self.application, request.user)
        except ApplicationNotReviewable:
            messages.error(request, _("Only submitted applications can be picked up for review."))
        else:
            messages.success(request, _("The application is now under review."))
        return redirect("solicitation_reviews:application", **kwargs)


class ReviewAnswerFileView(SolicitationReviewMixin, View):
    def get(self, request, *args, **kwargs):
        answer = get_object_or_404(self.application.answers, pk=kwargs["answer_id"], file__gt="")
        return stored_file_response(answer.file, Path(answer.file.name).name)


# Public marketplace ---------------------------------------------------------------------------------------------

CARD_RELATED = ("organization", "country", "delivery_type")


class MarketplaceListView(WaffleSwitchMixin, FiltersAppliedMixin, FilterView):
    """Every solicitation an organization can apply to. Not scoped to an organization and, unlike every other
    view here, open to visitors who aren't logged in."""

    waffle_switch = SOLICITATIONS
    filterset_class = MarketplaceFilterSet
    template_name = "solicitation/marketplace_list.html"
    context_object_name = "solicitations"
    paginate_by = 12  # fills whole rows of the 1, 2 and 3 column grid

    invited_tab = False

    def get_queryset(self):
        solicitations = (
            Solicitation.objects.invited_to(self.request.user) if self.invited_tab else Solicitation.objects.public()
        )
        # Soonest deadline first.
        return solicitations.select_related(*CARD_RELATED).order_by("application_deadline", "pk")

    def get_context_data(self, **kwargs):
        tab_counts = {"public": Solicitation.objects.public().count()}
        if self.request.user.is_authenticated:
            tab_counts["invited"] = Solicitation.objects.invited_to(self.request.user).count()
        return super().get_context_data(
            tab_counts=tab_counts,
            filter_form=self.filterset.form,
            filters_applied_count=self._filters_applied_count(),
            **kwargs,
        )

    def _filters_applied_count(self):
        form = self.filterset.form
        if not form.is_valid():
            return 0
        return sum(1 for value in form.cleaned_data.values() if value)


class InvitedMarketplaceView(LoginRequiredMixin, MarketplaceListView):
    invited_tab = True


class MarketplaceDetailView(WaffleSwitchMixin, DetailView):
    """One open solicitation's scope, budget and deadline, without its questions or criteria. Private ones are
    only found by members of the organization that posted them and of the organizations they invited."""

    waffle_switch = SOLICITATIONS
    template_name = "solicitation/marketplace_detail.html"
    context_object_name = "solicitation"
    slug_field = "solicitation_id"
    slug_url_kwarg = "solicitation_id"

    def get_queryset(self):
        return (
            Solicitation.objects.filter(status=Solicitation.Status.ACTIVE)
            .visible_to(self.request.user)
            .select_related(*CARD_RELATED)
            .prefetch_related("attachments")
        )

    def get_context_data(self, **kwargs):
        path = [
            {"title": _("Marketplace"), "url": reverse("marketplace:list")},
            {"title": self.object.title, "url": self.request.path},
        ]
        return super().get_context_data(path=path, **kwargs)


class MarketplaceAttachmentView(WaffleSwitchMixin, View):
    """Downloads one of an open solicitation's attachments, for whoever can see its details."""

    waffle_switch = SOLICITATIONS

    def get(self, request, solicitation_id, attachment_id):
        attachment = get_object_or_404(
            SolicitationAttachment,
            pk=attachment_id,
            solicitation__in=Solicitation.objects.filter(status=Solicitation.Status.ACTIVE).visible_to(request.user),
            solicitation__solicitation_id=solicitation_id,
        )
        return stored_file_response(attachment.file, filename=attachment.filename)
