from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db.models import CharField, Count, DecimalField, F, Max, OuterRef, Prefetch, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce, Concat
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.utils.timezone import now
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST
from django.views.generic import CreateView, ListView, UpdateView
from waffle import flag_is_active

from commcare_connect.flags.flag_names import LEARN_LESS_OPPORTUNITIES
from commcare_connect.opportunity.forms import (
    HQApiKeyCreateForm,
    OpportunityInitForm,
    OpportunityInitUpdateForm,
    fixed_server_api_key_choices,
    reloaded_api_key_selection,
)
from commcare_connect.opportunity.models import (
    Opportunity,
    OpportunityAccess,
    PaymentInvoice,
    UserVisit,
    VisitReviewStatus,
    VisitValidationStatus,
)
from commcare_connect.opportunity.tasks import create_learn_modules_and_deliver_units
from commcare_connect.opportunity.views import OpportunityObjectMixin
from commcare_connect.organization.decorators import (
    can_act_as_program_manager_user,
    is_user_pm_org_admin,
    org_admin_access_required,
    org_pm_required,
    org_view_access_required,
    program_admin_access_required,
)
from commcare_connect.organization.models import Organization
from commcare_connect.program.forms import ProgramForm
from commcare_connect.program.models import Program, ProgramApplication, ProgramApplicationStatus
from commcare_connect.program.tasks import (
    send_opportunity_created_email,
    send_program_invite_applied_email,
    send_program_invite_email,
)
from commcare_connect.utils.db import get_object_by_uuid_or_int
from commcare_connect.utils.security_log import log_denied_as_not_found

from .utils import AccessLevel, program_access_level_from_request, programs_accessible_to_org

ALLOWED_ORDERINGS = {
    "name": "name",
    "-name": "-name",
    "start_date": "start_date",
    "-start_date": "-start_date",
    "end_date": "end_date",
    "-end_date": "-end_date",
}


class ProgramCreateOrUpdate(UpdateView):
    model = Program
    form_class = ProgramForm
    template_name = "program/program_form.html"

    slug_field = "program_id"
    slug_url_kwarg = "pk"
    pk_url_kwarg = None

    def get_object(self, queryset=None):
        pk = self.kwargs.get("pk")
        if pk:
            return super().get_object(queryset)
        return None

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        kwargs["organization"] = self.request.org
        return kwargs

    def form_valid(self, form):
        is_edit = self.object is not None
        response = super().form_valid(form)
        status = ("created", "updated")[is_edit]
        message = f"Program '{self.object.name}' {status} successfully."
        messages.success(self.request, message)
        if self.request.htmx:
            res = HttpResponse()
            res["HX-Redirect"] = self.get_success_url()
            return res

        return response

    def form_invalid(self, form):
        if self.request.htmx:  # For HTMX requests, return only the form fragment
            return self.render_to_response(self.get_context_data(form=form))
        return super().form_invalid(form)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        if self.object:
            context["hx_post_url"] = reverse("program:edit", args=[self.request.org.slug, self.object.program_id])
            context["hx_target"] = "#program-edit-form"
        else:
            context["hx_post_url"] = reverse("program:init", args=[self.request.org.slug])
            context["hx_target"] = "#program-add-form"

        return context

    def get_success_url(self):
        return reverse("program:home", kwargs={"org_slug": self.request.org.slug})


@method_decorator(org_pm_required, name="dispatch")
class ProgramCreate(ProgramCreateOrUpdate):
    """There is no program yet to have a relationship with, so it is the org that decides."""


@method_decorator(program_admin_access_required, name="dispatch")
class ProgramUpdate(ProgramCreateOrUpdate):
    """Editing an existing program requires admin access on that program."""


@method_decorator(program_admin_access_required, name="dispatch")
class ProgramOpportunityList(ListView):
    model = Opportunity
    paginate_by = 10
    default_ordering = "name"
    template_name = "opportunity/opportunity_list.html"

    def get_queryset(self):
        ordering = self.request.GET.get("sort", self.default_ordering)
        ordering = ALLOWED_ORDERINGS.get(ordering, self.default_ordering)
        program_id = self.kwargs.get("pk")
        return Opportunity.objects.filter(program__program_id=program_id).order_by(ordering)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["program"] = get_object_or_404(Program, program_id=self.kwargs.get("pk"))
        context["opportunity_init_url"] = reverse(
            "program:opportunity_init", kwargs={"org_slug": self.request.org.slug, "pk": self.kwargs.get("pk")}
        )
        context["base_template"] = "program/base.html"
        return context


class ProgramOpportunityInitMixin:
    """Shared by the create and edit pages of the opportunity setup wizard's first step."""

    model = Opportunity
    template_name = "opportunity/opportunity_init.html"
    context_object_name = "opportunity"
    opportunity_created = False
    program = None

    def dispatch(self, request, *args, **kwargs):
        # Resolve the program before the access check: the check filters on the program id, which raises a
        # ValidationError when it is not a valid UUID.
        try:
            self.program = Program.objects.get(program_id=self.kwargs.get("pk"))
        except (Program.DoesNotExist, ValidationError):
            messages.error(request, "Program not found.")
            return redirect(reverse("program:home", kwargs={"org_slug": request.org.slug}))
        return self._dispatch_as_program_admin(request, *args, **kwargs)

    @method_decorator(program_admin_access_required)
    def _dispatch_as_program_admin(self, request, *args, **kwargs):
        return super().dispatch(request, *args, **kwargs)

    def get_success_url(self):
        return reverse("opportunity:add_payment_units", args=(self.request.org.slug, self.object.opportunity_id))

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        kwargs["org_slug"] = self.request.org.slug
        kwargs["program"] = self.program
        # On the edit page `get_object` has set `request.opportunity`, so the flag can be on for the opportunity.
        kwargs["learn_less_enabled"] = flag_is_active(self.request, LEARN_LESS_OPPORTUNITIES)
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["api_key_form"] = HQApiKeyCreateForm(auto_id="api_key_form_id_for_%s")
        context["opportunity_created"] = self.opportunity_created
        context["program"] = self.program
        return context


class ProgramOpportunityInit(ProgramOpportunityInitMixin, CreateView):
    form_class = OpportunityInitForm

    def form_valid(self, form):
        response = super().form_valid(form)
        create_learn_modules_and_deliver_units(self.object.id)
        send_opportunity_created_email(self.object.id)
        return response


class ProgramOpportunityInitUpdate(ProgramOpportunityInitMixin, OpportunityObjectMixin, UpdateView):
    form_class = OpportunityInitUpdateForm
    opportunity_created = True

    def get_opportunity_queryset(self):
        return Opportunity.objects.filter(program=self.program)


@program_admin_access_required
@require_GET
def opportunity_api_key_options(request, org_slug, pk, opp_id):
    """The options for the API key select on the opportunity Edit page, reloaded after the user adds a key. Program
    admins only, like that select."""
    opportunity = get_object_by_uuid_or_int(
        Opportunity.objects.filter(program=request.program).select_related("api_key__user"),
        opp_id,
        uuid_field="opportunity_id",
    )
    choices = fixed_server_api_key_choices(opportunity, request.user)
    # htmx sends the select's own value with the reload, which is the admin's unsaved pick.
    selected = reloaded_api_key_selection(choices, request.GET.get("api_key"), opportunity)
    return render(request, "opportunity/partials/api_key_options.html", {"choices": choices, "selected": selected})


@program_admin_access_required
@require_POST
def invite_organization(request, org_slug, pk):
    requested_org_slug = request.POST.get("organization")
    organization = get_object_or_404(Organization, slug=requested_org_slug)
    if organization == request.org:
        messages.error(request, f"Cannot invite organization {organization.name} to program.")
        return redirect(reverse("program:applications", kwargs={"org_slug": org_slug, "pk": pk}))
    program = get_object_or_404(Program, program_id=pk)

    obj, created = ProgramApplication.objects.update_or_create(
        program=program,
        organization=organization,
        defaults={
            "status": ProgramApplicationStatus.INVITED,
            "created_by": request.user.email,
            "modified_by": request.user.email,
        },
    )

    if created:
        messages.success(request, _("Organization invited successfully!"))
    else:
        messages.info(request, _("The invitation for this organization has been updated."))

    send_program_invite_email(obj.id)

    return redirect(reverse("program:home", kwargs={"org_slug": org_slug}))


@login_required
@require_POST
def manage_application(request, org_slug, application_id, action):
    application = get_object_or_404(ProgramApplication, id=application_id)
    if program_access_level_from_request(request, application.program) < AccessLevel.ADMIN:
        log_denied_as_not_found()
        raise Http404()

    redirect_url = reverse("program:home", kwargs={"org_slug": org_slug})

    status_mapping = {
        "accept": ProgramApplicationStatus.ACCEPTED,
        "reject": ProgramApplicationStatus.REJECTED,
    }

    new_status = status_mapping.get(action, None)
    if new_status is None:
        return redirect(redirect_url)

    application.status = new_status
    application.modified_by = request.user.email
    application.save()

    return redirect(redirect_url)


@require_POST
@org_admin_access_required
def apply_or_decline_application(request, application_id, action, org_slug=None, pk=None):
    application = get_object_or_404(
        ProgramApplication, program_application_id=application_id, status=ProgramApplicationStatus.INVITED
    )
    # The invitee answers its own invitation, so the org in scope must be the invited one --
    # the program's own orgs hold admin access over it and must not answer on its behalf.
    if application.organization_id != request.org.id:
        raise Http404()

    redirect_url = reverse("program:home", kwargs={"org_slug": org_slug})

    action_map = {
        "apply": {
            "status": ProgramApplicationStatus.APPLIED,
            "message": f"Application for the program '{application.program.name}' has been successfully submitted.",
        },
        "decline": {
            "status": ProgramApplicationStatus.DECLINED,
            "message": f"The application for the program '{application.program.name}' has been marked as 'Declined'.",
        },
    }

    if action not in action_map:
        return HttpResponse(headers={"HX-Redirect": redirect_url})

    application.status = action_map[action]["status"]
    application.modified_by = request.user.email
    application.save()

    if action == "apply":
        send_program_invite_applied_email(application.id)

    return HttpResponse(headers={"HX-Redirect": redirect_url})


@org_view_access_required
def program_home(request, org_slug):
    org = Organization.objects.get(slug=org_slug)
    if can_act_as_program_manager_user(request.user, org):
        return program_manager_home(request, org)
    return network_manager_home(request, org)


def program_manager_home(request, org):
    program_applications_prefetch = Prefetch(
        "programapplication_set",
        queryset=ProgramApplication.objects.select_related("organization").annotate(
            current_budget=Coalesce(
                Sum(
                    "program__opportunity__total_budget",
                    filter=Q(program__opportunity__organization=F("organization")),
                ),
                Value(0),
            )
        ),
        to_attr="applications_with_budget",
    )

    programs_qs = (
        programs_accessible_to_org(org)
        .order_by("-start_date")
        .annotate(
            invited=Count("programapplication"),
            applied=Count(
                "programapplication",
                filter=Q(
                    programapplication__status__in=[
                        ProgramApplicationStatus.APPLIED,
                        ProgramApplicationStatus.ACCEPTED,
                    ]
                ),
            ),
            accepted=Count(
                "programapplication",
                filter=Q(programapplication__status=ProgramApplicationStatus.ACCEPTED),
            ),
        )
        .prefetch_related(program_applications_prefetch, "watchers")
    )

    programs = list(programs_qs)
    program_ids_with_standard_access = []
    for program in programs:
        applications = getattr(program, "applications_with_budget", [])
        program.allocated_budget = sum(application.current_budget for application in applications)
        access = program_access_level_from_request(request, program)
        program.user_has_admin_access = access >= AccessLevel.ADMIN
        if access >= AccessLevel.STANDARD:
            program_ids_with_standard_access.append(program.id)

    pending_review_data = (
        UserVisit.objects.filter(
            status=VisitValidationStatus.approved,
            review_status=VisitReviewStatus.pending,
            opportunity__program__in=programs_qs,
        )
        .exclude(opportunity__automatic_visit_verification=True)
        .values(
            "opportunity__id", "opportunity__opportunity_id", "opportunity__name", "opportunity__organization__name"
        )
        .annotate(count=Count("id"))
    )

    pending_review = _make_recent_activity_data(pending_review_data, org.slug, "opportunity:worker_deliver")

    pending_payments_data = (
        PaymentInvoice.objects.filter(
            # the invoice list needs standard access, so a watcher must not be sent there
            opportunity__program_id__in=program_ids_with_standard_access,
            payment__isnull=True,
        )
        .values(
            "opportunity__id", "opportunity__opportunity_id", "opportunity__name", "opportunity__organization__name"
        )
        .annotate(
            count=Concat(
                F("opportunity__currency__code"),
                Value(" "),
                Sum("amount"),
                output_field=CharField(),
            )
        )
    )

    pending_payments = _make_recent_activity_data(
        pending_payments_data, org.slug, "opportunity:invoice_list", small_text=True, opportunity_slug="opp_id"
    )

    organizations = Organization.objects.exclude(pk=org.pk).order_by("name")
    recent_activities = [
        {"title": "Pending Review", "rows": pending_review},
        {"title": "Pending Invoices", "rows": pending_payments},
    ]

    context = {
        "programs": programs,
        "organizations": organizations,
        "recent_activities": recent_activities,
        "is_program_manager": is_user_pm_org_admin(request.user, org),
    }
    return render(request, "program/pm_home.html", context)


def network_manager_home(request, org):
    programs = (
        Program.objects.filter(programapplication__organization=org)
        .annotate(
            status=F("programapplication__status"),
            invite_date=F("programapplication__date_created"),
            application_id=F("programapplication__id"),
            application_program_application_id=F("programapplication__program_application_id"),
        )
        .prefetch_related(
            Prefetch(
                "opportunity_set",
                queryset=Opportunity.objects.filter(organization=org),
                to_attr="opportunities_for_org",
            )
        )
    )

    results = sorted(programs, key=lambda x: (x.invite_date, x.start_date), reverse=True)

    pending_review_data = (
        UserVisit.objects.filter(
            status="pending",
            opportunity__organization=org,
        )
        .exclude(opportunity__automatic_visit_verification=True)
        .values(
            "opportunity__id", "opportunity__opportunity_id", "opportunity__name", "opportunity__organization__name"
        )
        .annotate(count=Count("id", distinct=True))
    )
    pending_review = _make_recent_activity_data(pending_review_data, org.slug, "opportunity:worker_deliver")
    access_qs = OpportunityAccess.objects.filter(opportunity__organization=org)

    payment_accrued_sum_sq = (
        OpportunityAccess.objects.filter(opportunity_id=OuterRef("id"))
        .values("opportunity_id")
        .annotate(total=Sum("payment_accrued"))
        .values("total")[:1]
    )
    payment_amount_sum_sq = (
        OpportunityAccess.objects.filter(opportunity_id=OuterRef("id"))
        .values("opportunity_id")
        .annotate(total=Sum("payment__amount"))
        .values("total")[:1]
    )
    pending_payments_data_opps = (
        Opportunity.objects.filter(organization=org)
        .annotate(
            pending_payment=Coalesce(Subquery(payment_accrued_sum_sq), 0, output_field=DecimalField())
            - Coalesce(Subquery(payment_amount_sum_sq), 0, output_field=DecimalField())
        )
        .filter(pending_payment__gte=0)
    )
    pending_payments_data = [
        {
            "opportunity__id": data.id,
            "opportunity__opportunity_id": data.opportunity_id,
            "opportunity__name": data.name,
            "opportunity__organization__name": data.organization.name,
            "count": f"{data.currency_code} {data.pending_payment}",
        }
        for data in pending_payments_data_opps
    ]
    pending_payments = _make_recent_activity_data(
        pending_payments_data, org.slug, "opportunity:worker_payments", small_text=True
    )

    three_days_before = now() - timedelta(days=3)
    inactive_workers_data = (
        access_qs.annotate(
            learn_module_date=Max("completedmodule__date"),
            user_visit_date=Max("uservisit__visit_date"),
        )
        .filter(Q(user_visit_date__lte=three_days_before) | Q(learn_module_date__lte=three_days_before))
        .values(
            "opportunity__id", "opportunity__opportunity_id", "opportunity__name", "opportunity__organization__name"
        )
        .annotate(count=Count("id", distinct=True))
    )
    inactive_workers = _make_recent_activity_data(inactive_workers_data, org.slug, "opportunity:worker_list")
    recent_activities = [
        {"title": "Pending Review", "rows": pending_review},
        {"title": "Pending Payments", "rows": pending_payments},
        {"title": "Inactive Connect Workers", "rows": inactive_workers},
    ]
    context = {
        "programs": results,
        "recent_activities": recent_activities,
        "is_program_manager": False,
    }
    return render(request, "program/nm_home.html", context)


def _make_recent_activity_data(
    data: list[dict],
    org_slug: str,
    url_slug: str,
    small_text=False,
    opportunity_slug="opp_id",
):
    return [
        {
            "opportunity__name": row["opportunity__name"],
            "opportunity__organization__name": row["opportunity__organization__name"],
            "count": row.get("count", 0),
            "url": reverse(
                url_slug, kwargs={"org_slug": org_slug, opportunity_slug: row["opportunity__opportunity_id"]}
            ),
            "small_text": small_text,
        }
        for row in data
    ]
