"""The solicitations the signed-in user reviews."""

from functools import cached_property
from pathlib import Path

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import Prefetch
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.utils.translation import gettext_lazy as _
from django.views import View
from django.views.generic import FormView
from django_tables2 import SingleTableView
from waffle.mixins import WaffleSwitchMixin

from commcare_connect.flags.switch_names import SOLICITATIONS
from commcare_connect.organization.decorators import org_view_access_required
from commcare_connect.solicitation.forms import ApplicationReviewForm
from commcare_connect.solicitation.models import (
    Solicitation,
    SolicitationApplication,
    SolicitationCriterionScore,
    SolicitationReviewer,
)
from commcare_connect.solicitation.services import (
    ApplicationNotReviewable,
    ReviewAlreadySubmitted,
    pick_up_application,
    save_review,
)
from commcare_connect.solicitation.tables import ReviewerApplicationTable, SolicitationReviewsTable
from commcare_connect.utils.file import stored_file_response
from commcare_connect.utils.tables import get_validated_page_size


class PageSizeMixin:
    def get_paginate_by(self, table_data):
        return get_validated_page_size(self.request)


@method_decorator(org_view_access_required, name="dispatch")
class MyReviewsView(WaffleSwitchMixin, PageSizeMixin, SingleTableView):
    waffle_switch = SOLICITATIONS
    table_class = SolicitationReviewsTable
    template_name = "solicitation/my_reviews.html"

    def get_queryset(self):
        return (
            Solicitation.objects.filter(organization=self.request.org)
            .reviewed_by(self.request.user)
            .order_by("application_deadline", "pk")
        )


class SolicitationReviewMixin(WaffleSwitchMixin):
    waffle_switch = SOLICITATIONS

    @method_decorator(org_view_access_required)
    def dispatch(self, request, *args, **kwargs):
        return super().dispatch(request, *args, **kwargs)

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
        return redirect(
            "solicitation_reviews:application",
            self.request.org.slug,
            self.solicitation.solicitation_id,
            self.application.application_id,
        )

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
