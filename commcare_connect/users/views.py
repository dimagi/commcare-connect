import uuid
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required, permission_required
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.contrib.messages.views import SuccessMessageMixin
from django.db import transaction
from django.db.models import Count, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce
from django.http import HttpResponse, JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.utils.html import format_html
from django.utils.timezone import now
from django.utils.translation import gettext_lazy as _
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST
from django.views.generic import FormView, RedirectView, TemplateView, UpdateView, View
from oauth2_provider.contrib.rest_framework import OAuth2Authentication
from oauth2_provider.views.mixins import ClientProtectedResourceMixin
from rest_framework.decorators import api_view, authentication_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView
from waffle.models import Switch

from commcare_connect.connect_id_client.main import fetch_demo_user_tokens, get_user_otp
from commcare_connect.connect_id_client.models import ConnectIdUser
from commcare_connect.flags.models import Flag
from commcare_connect.opportunity.forms import BilledEntityForm, DeliveryTypeForm
from commcare_connect.opportunity.models import (
    BilledEntity,
    DeliveryType,
    HQApiKey,
    Opportunity,
    OpportunityAccess,
    UserInvite,
    UserInviteStatus,
)
from commcare_connect.opportunity.tables import BilledEntityTable, DeliveryTypeTable
from commcare_connect.opportunity.tasks import update_user_and_send_invite
from commcare_connect.organization.forms import PrimarySectorForm
from commcare_connect.organization.models import PrimarySector
from commcare_connect.organization.tables import PrimarySectorTable
from commcare_connect.program.models import Program
from commcare_connect.users.forms import ManualUserOTPForm, SelectOrganizationForm
from commcare_connect.users.helpers import CURRENT_ORG_SESSION_KEY
from commcare_connect.users.managed_options import (
    ManagedOptionCreateView,
    ManagedOptionDeleteView,
    ManagedOptionListView,
    ManagedOptionMixin,
    ManagedOptionUpdateView,
)
from commcare_connect.utils.db import get_object_or_list_by_uuid_or_int
from commcare_connect.utils.error_codes import ErrorCodes
from commcare_connect.utils.permission_const import (
    DEMO_USER_ACCESS,
    INVOICE_REPORT_ACCESS,
    KPI_REPORT_ACCESS,
    MANAGE_INTERNAL_PERMISSIONS,
    ORG_MANAGEMENT_SETTINGS_ACCESS,
    OTP_ACCESS,
    PRODUCT_FEATURES_ACCESS,
)

from .helpers import hq_user_error_response
from .models import ConnectIDUserLink

User = get_user_model()


class UserUpdateView(LoginRequiredMixin, SuccessMessageMixin, UpdateView):
    model = User
    fields = ["name"]
    success_message = _("Information successfully updated")
    template_name = "users/user_form.html"

    def get_success_url(self):
        assert self.request.user.is_authenticated  # for mypy to know that the user is authenticated
        return reverse("account_email")

    def get_object(self):
        return self.request.user


user_update_view = UserUpdateView.as_view()


class UserRedirectView(LoginRequiredMixin, RedirectView):
    permanent = False

    def get_redirect_url(self):
        memberships = self.request.user.memberships
        count = memberships.count()
        if not count:
            return reverse("no_organization")
        # Someone in several picks one when none is remembered: right after logging in, or after leaving it.
        if count > 1 and not self._remembers_one_of(memberships):
            return reverse("users:select_organization")
        organization = self.request.org
        if organization:
            return reverse("opportunity:list", kwargs={"org_slug": organization.slug})
        return reverse("account_email")

    def _remembers_one_of(self, memberships):
        remembered_slug = self.request.session.get(CURRENT_ORG_SESSION_KEY)
        return bool(remembered_slug) and memberships.filter(organization__slug=remembered_slug).exists()


user_redirect_view = UserRedirectView.as_view()


class SelectOrganizationView(LoginRequiredMixin, TemplateView):
    """Asks someone in several organizations which one to work in, then opens it."""

    template_name = "account/select_organization.html"

    def get(self, request, *args, **kwargs):
        # Bound only once something was picked, so the first visit doesn't show a "required" error.
        data = request.GET if "organization" in request.GET else None
        form = SelectOrganizationForm(data, user=request.user)
        if form.fields["organization"].queryset.count() < 2:
            return redirect("users:redirect")
        if form.is_valid():
            return redirect("opportunity:list", org_slug=form.cleaned_data["organization"].slug)
        return self.render_to_response(self.get_context_data(form=form))


@method_decorator(csrf_exempt, name="dispatch")
class CreateUserLinkView(ClientProtectedResourceMixin, View):
    def post(self, request):
        commcare_username = request.POST.get("commcare_username")
        connect_username = request.POST.get("connect_username")
        if not commcare_username or not connect_username:
            return HttpResponse("commcare_username and connect_username required", status=400)
        try:
            user = User.objects.get(username=connect_username)
        except User.DoesNotExist:
            return HttpResponse("connect user does not exist", status=400)
        user_link, new = ConnectIDUserLink.objects.get_or_create(commcare_username=commcare_username, user=user)
        if new:
            return HttpResponse(status=201)
        else:
            return HttpResponse(status=200)


create_user_link_view = CreateUserLinkView.as_view()


@csrf_exempt
@api_view(["POST"])
@authentication_classes([OAuth2Authentication])
def start_learn_app(request):
    opportunity_id = request.POST.get("opportunity")
    if opportunity_id is None:
        return Response({"error_code": ErrorCodes.OPPORTUNITY_REQUIRED}, status=400)
    opportunity = get_object_or_list_by_uuid_or_int(
        queryset=Opportunity.objects.all(),
        pk_or_pk_list=opportunity_id,
        uuid_field="opportunity_id",
    )
    # Checked first, so a caller without access learns nothing about the opportunity and gets no HQ user.
    try:
        access_object = OpportunityAccess.objects.get(user=request.user, opportunity=opportunity)
    except OpportunityAccess.DoesNotExist:
        return Response({"error_code": ErrorCodes.NO_OPPORTUNITY_ACCESS}, status=400)
    if opportunity.learn_app_id is None:
        # Phone apps that support learn-less opportunities claim them instead; this guards older or buggy callers.
        return Response({"error_code": ErrorCodes.NO_LEARN_APP}, status=400)
    domain = opportunity.learn_app.cc_domain
    if error_response := hq_user_error_response(request.user, domain, opportunity):
        return error_response
    with transaction.atomic():
        # Only the fields changed here are saved: the access was read before the HQ call, and a full save would
        # undo anything committed meanwhile, such as the worker being suspended or a form updating last_active.
        changed_fields = ["accepted"]
        if access_object.date_learn_started is None:
            access_object.date_learn_started = now()
            changed_fields.append("date_learn_started")

            if not access_object.last_active or access_object.last_active < access_object.date_learn_started:
                access_object.last_active = access_object.date_learn_started
                changed_fields.append("last_active")

        access_object.accept_invite()
        access_object.save(update_fields=changed_fields)
    return Response()


class InviteRedirectView(RedirectView):
    permanent = False

    def get_redirect_url(self, *args, **kwargs):
        # The <uuid:> URL converter already rejects non-UUIDs with a 404, so
        # this try/except is unreachable in practice. It's kept to satisfy
        # CodeQL's py/url-redirection rule, which doesn't model Django URL
        # converters as sanitizers.
        try:
            opportunity_uuid = str(uuid.UUID(str(kwargs["opportunity_uuid"])))
        except (ValueError, TypeError):
            return None
        params = urlencode(
            {
                "id": "org.commcare.dalvik",
                "hl": "en_US",
                "referrer": f"opp={opportunity_uuid}",
            }
        )
        return f"https://play.google.com/store/apps/details?{params}"


class AcceptInviteView(View):
    def get(self, request, invite_id):
        try:
            access = OpportunityAccess.objects.get(invite_id=invite_id)
        except OpportunityAccess.DoesNotExist:
            return HttpResponse("This link is invalid. Please try again", status=404)
        get_token(request)
        return render(
            request,
            "users/accept_invite_confirm.html",
            context={
                "opportunity_name": access.opportunity.name,
            },
        )

    def post(self, request, invite_id):
        try:
            o = OpportunityAccess.objects.get(invite_id=invite_id)
        except OpportunityAccess.DoesNotExist:
            return HttpResponse("This link is invalid. Please try again", status=404)

        if o.accepted:
            return HttpResponse(
                _(
                    "This invitation has already been accepted. Open your Connect App to "
                    "see more information about the opportunity and begin learning"
                )
            )

        o.accept_invite()
        o.save()
        return HttpResponse(
            _(
                "Thank you for accepting the invitation. Open your Connect App to "
                "see more information about the opportunity and begin learning"
            )
        )


@login_required
@permission_required(DEMO_USER_ACCESS)
@require_GET
def demo_user_tokens(request):
    users = fetch_demo_user_tokens()
    return render(request, "users/demo_tokens.html", {"demo_users": users})


class SMSStatusCallbackView(APIView):
    permission_classes = [AllowAny]

    def post(self, *args, **kwargs):
        message_sid = self.request.data.get("MessageSid", None)
        message_status = self.request.data.get("MessageStatus", None)
        if not message_sid:
            return Response({"error": "MessageSid is required."}, status=400)
        user_invite = get_object_or_404(UserInvite, message_sid=message_sid)
        if not user_invite.status == UserInviteStatus.accepted:
            if message_status == "delivered":
                user_invite.status = UserInviteStatus.sms_delivered
                user_invite.notification_date = now()
            if message_status == "undelivered":
                user_invite.status = UserInviteStatus.sms_not_delivered
            user_invite.save()
        return Response(status=200)


# used for loading api key dropdown
@require_GET
@login_required
def get_api_keys(request):
    hq_server = request.GET.get("hq_server")
    if not hq_server:
        return HttpResponse(format_html("<option value=''>{}</option>", "Select a HQ Server to load API Keys."))

    api_keys = HQApiKey.objects.filter(hq_server=hq_server, user=request.user).order_by("-date_created")
    if not api_keys:
        return HttpResponse(headers={"HX-Trigger": "no-api-keys-found"})

    options = []
    options.append(format_html("<option value=''>{}</option>", "Select an API key"))
    for api_key in api_keys:
        options.append(format_html("<option value='{}'>{}</option>", api_key.id, api_key.masked))
    return HttpResponse("\n".join(options))


@method_decorator(csrf_exempt, name="dispatch")
class CheckInvitedUserView(ClientProtectedResourceMixin, View):
    def get(self, request, *args, **kwargs):
        phone_number = request.GET.get("phone_number")
        invited = False
        if phone_number:
            invited = UserInvite.objects.filter(phone_number=phone_number).exists()
        return JsonResponse({"invited": invited})


@method_decorator(csrf_exempt, name="dispatch")
class UserToggleView(ClientProtectedResourceMixin, View):
    # This takes a username or phone_number query parameter
    # but ignoring for now since all toggles are global switches
    def get(self, request, *args, **kwargs):
        user = None
        username = request.GET.get("username")
        number = request.GET.get("number")
        active_flags = set()
        users = []
        if username is not None:
            users = User.objects.filter(username=username)
        elif number is not None:
            users = User.objects.filter(phone_number=number)
        for user in users:
            active_flags.update(Flag.active_flags_for_user(user, True).values_list("name", flat=True))
        all_flags = list(Flag.objects.all().values("name", "created", "modified"))
        for flag in all_flags:
            flag["active"] = flag["name"] in active_flags
        switches = list(Switch.objects.all().values("name", "active", "created", "modified"))
        toggles = all_flags + switches
        return JsonResponse({"toggles": toggles})


@method_decorator(csrf_exempt, name="dispatch")
class ResendInvitesView(ClientProtectedResourceMixin, View):
    def post(self, request, *args, **kwargs):
        username = request.POST.get("username")
        name = request.POST.get("name")
        phone_number = request.POST.get("phone_number")
        user = ConnectIdUser(username=username, name=name, phone_number=phone_number)
        opps = UserInvite.objects.filter(
            phone_number=user.phone_number, status=UserInviteStatus.not_found
        ).values_list("opportunity_id", flat=True)
        for opp_id in opps:
            update_user_and_send_invite(user, opp_id)
        return HttpResponse(status=200)


@method_decorator(csrf_exempt, name="dispatch")
class UpdateUserProfileView(ClientProtectedResourceMixin, View):
    """Called by PersonalID when a user changes their profile."""

    def post(self, request, *args, **kwargs):
        username = (request.POST.get("username") or "").strip()
        name = (request.POST.get("name") or "").strip()
        if not username or not name:
            return JsonResponse({"error": "invalid username or name"}, status=400)
        updated = User.objects.filter(username=username).update(name=name)
        return JsonResponse({"updated": bool(updated)})


class RetrieveUserOTPView(LoginRequiredMixin, PermissionRequiredMixin, FormView):
    template_name = "pages/connect_user_otp.html"
    form_class = ManualUserOTPForm
    permission_required = OTP_ACCESS

    @property
    def success_url(self):
        return reverse("users:connect_user_otp")

    def form_valid(self, form):
        otp = get_user_otp(form.cleaned_data["phone_number"])
        if otp is None:
            messages.error(
                self.request,
                "Failed to fetch OTP. Please make sure the number is correct and "
                "that the user has started their device seating process.",
            )
        else:
            messages.success(self.request, f"The user's OTP is: {otp}")

        return super().form_valid(form)

    def form_invalid(self, form):
        errors = ", ".join(form.errors["phone_number"])
        messages.error(self.request, f"{errors}")
        return super().form_invalid(form)


@login_required
@require_GET
def internal_features(request):
    if not request.user.show_internal_features:
        return redirect("users:redirect")

    features = [
        {
            "perm": OTP_ACCESS,
            "name": "Connect OTPs",
            "description": "Get OTPs for Connect Mobile Users.",
            "url": reverse("users:connect_user_otp"),
        },
        {
            "perm": DEMO_USER_ACCESS,
            "name": "Demo Users",
            "description": "Get OTPs for Demo Users.",
            "url": reverse("users:demo_users"),
        },
        {
            "perm": KPI_REPORT_ACCESS,
            "name": "KPI Report",
            "description": "Access the KPI reports dashboard.",
            "url": reverse("reports:delivery_stats_report"),
        },
        {
            "perm": KPI_REPORT_ACCESS,
            "name": "Delivery Stats Monthly Export",
            "description": "Manage who receives the monthly Delivery Stats email.",
            "url": reverse("reports:delivery_stats_recipients"),
        },
        {
            "perm": INVOICE_REPORT_ACCESS,
            "name": "Invoice Report",
            "description": "Access the Invoice reports dashboard.",
            "url": reverse("reports:invoice_report"),
        },
        {
            "perm": PRODUCT_FEATURES_ACCESS,
            "name": "Toggles & Switches",
            "description": "Manage feature flags and switches.",
            "url": reverse("flags:feature_flags"),
        },
        {
            "perm": MANAGE_INTERNAL_PERMISSIONS,
            "name": "Permission Management",
            "description": "Manage internal permissions for users.",
            "url": reverse("users:permission_management"),
        },
        {
            "perm": ORG_MANAGEMENT_SETTINGS_ACCESS,
            "name": "Primary Sectors",
            "description": "Manage the primary sector options for organization profiles.",
            "url": reverse("users:primary_sector_list"),
        },
        {
            "perm": ORG_MANAGEMENT_SETTINGS_ACCESS,
            "name": "Delivery Types",
            "description": "Manage the delivery type options for programs and opportunities.",
            "url": reverse("users:delivery_type_list"),
        },
        {
            "perm": ORG_MANAGEMENT_SETTINGS_ACCESS,
            "name": "Invoice Billed Entities",
            "description": "Manage the entities invoices can be billed to.",
            "url": reverse("users:billed_entity_list"),
        },
    ]

    return render(request, "users/internal_features.html", context={"features": features})


class BilledEntityMixin:
    model = BilledEntity
    form_class = BilledEntityForm
    url_prefix = "users:billed_entity"
    in_use_message = _("'%(name)s' is the default or is used by invoices, so it can't be deleted.")
    in_use_hint = _(
        "The default, or used by invoices, so it can't be deleted. Deactivate it instead, after making another "
        "entity the default if it's the default."
    )

    def form_valid(self, form):
        email = self.request.user.email
        form.instance.created_by = form.instance.created_by or email
        form.instance.modified_by = email
        return super().form_valid(form)


class BilledEntityListView(BilledEntityMixin, ManagedOptionListView):
    template_name = "users/billed_entities/list.html"
    table_class = BilledEntityTable

    def get_queryset(self):
        return BilledEntity.objects.annotate(
            invoice_count=Count("invoices"),
            in_use=BilledEntity.in_use_condition(),
        ).order_by("-is_default", "-is_active", "name")


class BilledEntityUpdateView(BilledEntityMixin, ManagedOptionUpdateView):
    def get_queryset(self):
        # Locked so a first invoice using this entity can't commit between the form's in-use check and the save.
        queryset = super().get_queryset()
        return queryset.select_for_update() if self.request.method == "POST" else queryset


class BilledEntityCreateView(BilledEntityMixin, ManagedOptionCreateView):
    pass


class BilledEntityDeleteView(BilledEntityMixin, ManagedOptionDeleteView):
    pass


class BilledEntityMakeDefaultView(BilledEntityMixin, ManagedOptionMixin, View):
    http_method_names = ["post"]

    def post(self, request, pk):
        # Locks every row (the table is tiny) so concurrent swaps queue instead of tripping the one-default constraint.
        list(BilledEntity.objects.select_for_update().order_by("pk"))
        entity = get_object_or_404(BilledEntity, pk=pk)
        if not entity.is_active:
            messages.error(request, _("'%(name)s' is inactive, so it can't be the default.") % {"name": entity.name})
        else:
            entity.make_default(modified_by=request.user.email)
            messages.success(request, _("'%(name)s' is now the default billed entity.") % {"name": entity.name})
        return redirect(self.url_name("list"))


class PrimarySectorMixin:
    model = PrimarySector
    form_class = PrimarySectorForm
    url_prefix = "users:primary_sector"
    in_use_message = _("'%(name)s' is used by one or more organizations and cannot be deleted.")
    in_use_hint = _("Used by organizations, so it cannot be deleted.")


class PrimarySectorListView(PrimarySectorMixin, ManagedOptionListView):
    template_name = "users/primary_sectors/list.html"
    table_class = PrimarySectorTable

    def get_queryset(self):
        return (
            PrimarySector.objects.annotate(organization_count=Count("organization"))
            .annotate(in_use=Q(organization_count__gt=0))
            .order_by("name")
        )


class PrimarySectorCreateView(PrimarySectorMixin, ManagedOptionCreateView):
    pass


class PrimarySectorUpdateView(PrimarySectorMixin, ManagedOptionUpdateView):
    pass


class PrimarySectorDeleteView(PrimarySectorMixin, ManagedOptionDeleteView):
    pass


class DeliveryTypeMixin:
    model = DeliveryType
    form_class = DeliveryTypeForm
    url_prefix = "users:delivery_type"
    in_use_message = _(
        "'%(name)s' is used by opportunities, programs, solicitations or worker credentials and cannot be deleted."
    )
    in_use_hint = _("Used by programs, opportunities, solicitations or worker credentials, so it cannot be deleted.")


class DeliveryTypeListView(DeliveryTypeMixin, ManagedOptionListView):
    template_name = "users/delivery_types/list.html"
    table_class = DeliveryTypeTable

    def get_queryset(self):
        # Subqueries rather than Count joins: two Counts would multiply each other's rows.
        return DeliveryType.objects.annotate(
            opportunity_count=_count_referencing(Opportunity),
            program_count=_count_referencing(Program),
            # Annotated so the list can disable Delete without a query per row.
            in_use=DeliveryType.in_use_condition(),
        ).order_by("name")


def _count_referencing(model):
    return Coalesce(
        Subquery(
            model.objects.filter(delivery_type=OuterRef("pk"))
            .order_by()
            .values("delivery_type")
            .annotate(count=Count("pk"))
            .values("count")
        ),
        0,
    )


class DeliveryTypeCreateView(DeliveryTypeMixin, ManagedOptionCreateView):
    pass


class DeliveryTypeUpdateView(DeliveryTypeMixin, ManagedOptionUpdateView):
    pass


class DeliveryTypeDeleteView(DeliveryTypeMixin, ManagedOptionDeleteView):
    pass


_DEFAULT_MODEL_PERMS = {"add_user", "change_user", "delete_user", "view_user"}


def _get_user_custom_permissions(user):
    """Get the custom permissions defined on the User model."""
    ct = ContentType.objects.get_for_model(User)
    custom_perms = Permission.objects.filter(content_type=ct).exclude(codename__in=_DEFAULT_MODEL_PERMS)
    user_perm_codenames = set(user.user_permissions.values_list("codename", flat=True))
    return [
        {
            "codename": perm.codename,
            "name": perm.name,
            "has_perm": perm.codename in user_perm_codenames,
        }
        for perm in custom_perms
    ]


@login_required
@permission_required(MANAGE_INTERNAL_PERMISSIONS, raise_exception=True)
@require_GET
def permission_management(request):
    return render(request, "users/permission_management.html")


@login_required
@permission_required(MANAGE_INTERNAL_PERMISSIONS, raise_exception=True)
@require_GET
def permission_management_search(request):
    email = request.GET.get("email", "").strip()
    context = {}
    if email:
        target_user = User.objects.filter(email__iexact=email).first()
        if target_user:
            context["target_user"] = target_user
            context["permissions"] = _get_user_custom_permissions(target_user)
            context["is_self"] = target_user == request.user
        else:
            context["not_found"] = True
    return render(request, "users/permission_management_results.html", context)


@login_required
@permission_required(MANAGE_INTERNAL_PERMISSIONS, raise_exception=True)
@require_POST
def permission_management_update(request):
    user_id = request.POST.get("user_id")
    try:
        target_user = User.objects.get(id=user_id)
    except (User.DoesNotExist, ValueError):
        return render(
            request,
            "users/permission_management_results.html",
            {"not_found": True},
        )

    selected_codenames = set(request.POST.getlist("permissions"))
    ct = ContentType.objects.get_for_model(User)
    custom_perms = Permission.objects.filter(content_type=ct).exclude(codename__in=_DEFAULT_MODEL_PERMS)

    is_self = target_user == request.user
    perms_to_add = []
    perms_to_remove = []
    for perm in custom_perms:
        if is_self and perm.codename == "manage_internal_permissions":
            continue
        if perm.codename in selected_codenames:
            perms_to_add.append(perm)
        else:
            perms_to_remove.append(perm)
    if perms_to_add:
        target_user.user_permissions.add(*perms_to_add)
    if perms_to_remove:
        target_user.user_permissions.remove(*perms_to_remove)

    context = {
        "target_user": target_user,
        "permissions": _get_user_custom_permissions(target_user),
        "is_self": is_self,
        "success": True,
    }
    return render(request, "users/permission_management_results.html", context)
