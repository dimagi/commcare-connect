"""The marketplace: open solicitations, shown with the current organization's applications and invitations."""

from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Prefetch
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.views import View
from django.views.generic import DetailView
from django_filters.views import FilterView
from waffle.mixins import WaffleSwitchMixin

from commcare_connect.flags.switch_names import SOLICITATIONS
from commcare_connect.solicitation.filters import MarketplaceFilterSet
from commcare_connect.solicitation.models import Solicitation, SolicitationApplication, SolicitationAttachment
from commcare_connect.solicitation.views.management import FiltersAppliedMixin
from commcare_connect.utils.file import stored_file_response

CARD_RELATED = ("organization", "country", "delivery_type")


class MarketplaceListView(WaffleSwitchMixin, FiltersAppliedMixin, FilterView):
    """Public solicitations, or on the Invitations tab those the user's current organization was invited to.
    Unlike every other view here, open to visitors who aren't logged in."""

    waffle_switch = SOLICITATIONS
    filterset_class = MarketplaceFilterSet
    template_name = "solicitation/marketplace_list.html"
    context_object_name = "solicitations"
    paginate_by = 12  # fills whole rows of the 1, 2 and 3 column grid

    invited_tab = False

    def get_queryset(self):
        solicitations = (
            Solicitation.objects.invited_to(self.request.org) if self.invited_tab else Solicitation.objects.public()
        )
        # Soonest deadline first.
        solicitations = solicitations.select_related(*CARD_RELATED).order_by("application_deadline", "pk")
        return self._with_own_application(solicitations)

    def get_context_data(self, **kwargs):
        # Logged-out visitors get no tabs, so nothing to count.
        tab_counts = None
        if self.request.user.is_authenticated:
            tab_counts = {
                "public": Solicitation.objects.public().count(),
                "invited": Solicitation.objects.invited_to(self.request.org).count(),
            }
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

    def _with_own_application(self, solicitations):
        """Gives each solicitation `own_applications`: the current organization's application to it, if any.

        Only for its admins, since only they can open the application.
        """
        if not (self.request.org_membership and self.request.org_membership.is_admin):
            return solicitations
        return solicitations.prefetch_related(
            Prefetch(
                "applications",
                queryset=SolicitationApplication.objects.filter(organization=self.request.org).select_related(
                    "organization"
                ),
                to_attr="own_applications",
            )
        )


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
        return super().get_context_data(path=path, **self._applicant_context(), **kwargs)

    def _applicant_context(self):
        """The current organization's application, for its admins, and where Apply leads, or None to hide it.

        Like the marketplace cards, only the organization the user is working in counts. Apply shows until that
        organization has an application, draft or sent; its admins then get a link to the application instead.
        Logged-out visitors, and users whose organization can't apply, get Apply without an organization picked,
        and the apply page explains what to do.
        """
        org_pk = getattr(self.request.org, "pk", None) if self.request.user.is_authenticated else None
        if org_pk is None:
            return {"application": None, "apply_url": self.object.apply_url()}
        application = self.object.applications.filter(organization_id=org_pk).select_related("organization").first()
        if application is not None:
            # Only admins can open an organization's application.
            membership = self.request.org_membership
            return {"application": application if membership and membership.is_admin else None, "apply_url": None}
        can_apply_as_org = self.object.applicant_organizations(self.request.user).filter(pk=org_pk).exists()
        return {
            "application": None,
            "apply_url": self.object.apply_url(self.request.org if can_apply_as_org else None),
        }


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
