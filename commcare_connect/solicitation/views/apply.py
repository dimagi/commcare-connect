"""Applying to a solicitation as the user's current organization."""

from functools import cached_property
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.views.generic import TemplateView
from waffle.mixins import WaffleSwitchMixin

from commcare_connect.flags.switch_names import SOLICITATIONS
from commcare_connect.solicitation.forms import MAX_ANSWER_FILE_SIZE_MB, ApplicationAnswersForm
from commcare_connect.solicitation.models import Solicitation, SolicitationApplication
from commcare_connect.solicitation.services import ApplicationNotEditable, save_application
from commcare_connect.utils.security_log import log_denied_as_not_found

# The answers form names the organization it was loaded for, so a save after switching organization in another tab
# is refused rather than stored under the new one.
APPLYING_AS_FIELD = "applying_as"


class SolicitationApplyView(WaffleSwitchMixin, LoginRequiredMixin, TemplateView):
    """Answers the solicitation's questions as the user's current organization, ``request.org``.

    Only its admins can apply for it; a user with no organization is asked to create one. Saving a draft keeps the
    answers without requiring them; submitting checks the required ones, sends the application and emails the
    submitter. A submitted application can't be changed here. Once the solicitation closes, the page says so
    instead of showing the form.
    """

    waffle_switch = SOLICITATIONS
    template_name = "solicitation/apply.html"

    def dispatch(self, request, *args, **kwargs):
        # The same check as org_admin_access_required, which can't be used here because it would also refuse users
        # with no organization, who are asked to create one instead.
        if request.user.is_authenticated and request.org and not request.org_access_level.has_admin:
            log_denied_as_not_found()
            raise Http404()
        return super().dispatch(request, *args, **kwargs)

    @cached_property
    def solicitation(self):
        # Closed ones are still found, so someone part-way through the form is told it closed rather than shown a 404.
        # Drafts and scheduled ones aren't live yet.
        solicitations = (
            Solicitation.objects.visible_to_applicant(self.request.user)
            .exclude(status__in=[Solicitation.Status.DRAFT, Solicitation.Status.SCHEDULED])
            .select_related("organization")
        )
        try:
            return solicitations.get(solicitation_id=self.kwargs["solicitation_id"])
        except Solicitation.DoesNotExist:
            log_denied_as_not_found()
            raise Http404()

    @cached_property
    def application(self):
        """The current organization's application, unsaved if it has none yet. Only for a user with an organization."""
        organization = self.request.org
        # Through the solicitation's manager, so the application reuses the solicitation already loaded.
        application = self.solicitation.applications.filter(organization=organization).select_related("organization")
        return application.first() or SolicitationApplication(
            solicitation=self.solicitation, organization=organization
        )

    @cached_property
    def cannot_apply_reason(self):
        """Why the current organization can't apply, or None. One that has already sent an application can always
        view it, even after the solicitation stops taking it, for example once it is made private."""
        organization = self.request.org
        if not organization or self.application.is_sent:
            return None
        return self.solicitation.cannot_apply_reason(organization)

    @property
    def editable(self):
        return bool(self.request.org) and not self.cannot_apply_reason and self.application.is_editable

    def get_context_data(self, **kwargs):
        if self.editable and "form" not in kwargs:
            kwargs["form"] = ApplicationAnswersForm(application=self.application)
        path = [
            {"title": _("Marketplace"), "url": reverse("marketplace:list")},
            {
                "title": self.solicitation.title,
                # The marketplace only shows open solicitations.
                "url": (
                    reverse("marketplace:detail", args=[self.solicitation.solicitation_id])
                    if self.solicitation.is_open
                    else None
                ),
            },
            {"title": _("Apply"), "url": self.request.path},
        ]
        create_org_url = f"{reverse('organization_create')}?{urlencode({'next': self.request.path})}"
        return super().get_context_data(
            solicitation=self.solicitation,
            organization=self.request.org or None,
            application=self.application if self.request.org else None,
            cannot_apply_reason=self.cannot_apply_reason,
            max_file_size_mb=MAX_ANSWER_FILE_SIZE_MB,
            path=path,
            create_org_url=create_org_url,
            **kwargs,
        )

    def post(self, request, *args, **kwargs):
        if not request.org:
            # The page shows no form without an organization.
            return HttpResponseBadRequest()
        if not self.solicitation.is_open:
            # The deadline passed while they were filling in the form: the page explains it closed.
            return self.render_to_response(self.get_context_data())
        if request.POST.get(APPLYING_AS_FIELD) != request.org.slug:
            # They switched organization in another tab after this form was loaded. Checked before whether the new
            # organization can apply, so they are told why nothing was saved; the Apply page then says whether it can.
            messages.warning(
                request,
                _("Nothing was saved, because you switched to %(name)s in another tab.") % {"name": request.org.name},
            )
            return redirect(self.solicitation.apply_url())
        if self.cannot_apply_reason:
            return HttpResponseBadRequest()
        if not self.editable:
            # Already sent, say by a second click on Submit or from an old tab: show it as it now stands.
            return redirect(self.application.applicant_url)
        submitting = "submit" in request.POST
        form = ApplicationAnswersForm(
            request.POST, request.FILES, application=self.application, require_answers=submitting
        )
        if not form.is_valid():
            return self.render_to_response(self.get_context_data(form=form))
        try:
            application = save_application(
                solicitation=self.solicitation,
                organization=request.org,
                answers=form,
                user=request.user,
                submit=submitting,
            )
        except ApplicationNotEditable as error:
            # Sent by another request while this one was being checked.
            return redirect(error.application.applicant_url)
        if submitting:
            messages.success(request, _("Application submitted. We've emailed you a confirmation."))
        else:
            messages.success(request, _("Draft saved. You can come back and finish it before the deadline."))
        return redirect(application.applicant_url)
