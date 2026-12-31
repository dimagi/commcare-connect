import uuid
from datetime import date
from functools import partial
from urllib.parse import urlencode

from allauth.account import app_settings as allauth_account_settings
from allauth.account.adapter import get_adapter
from allauth.account.utils import complete_signup, setup_user_email
from celery.result import AsyncResult
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.db import transaction
from django.http import (
    Http404,
    HttpRequest,
    HttpResponse,
    HttpResponseBadRequest,
    HttpResponseRedirect,
    JsonResponse,
)
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.html import format_html, format_html_join
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.safestring import mark_safe
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.http import require_GET
from django.views.generic import CreateView, FormView, UpdateView, View
from django.views.generic.detail import SingleObjectMixin
from django_filters.views import FilterView
from django_tables2 import RequestConfig, SingleTableMixin
from rest_framework.decorators import api_view
from waffle import switch_is_active
from waffle.mixins import WaffleSwitchMixin

from commcare_connect.flags.switch_names import SOLICITATIONS
from commcare_connect.opportunity.forms import ExportFormatForm
from commcare_connect.opportunity.helpers import opportunities_orphaned_by_removal
from commcare_connect.organization.context_selector import selector_tree
from commcare_connect.organization.decorators import org_admin_access_required, org_profile_edit_access_required
from commcare_connect.organization.filters import (
    ContactFilterSet,
    OrganizationFilterSet,
    SolicitationDirectoryFilterSet,
)
from commcare_connect.organization.forms import (
    ContactForm,
    ContactPocChangeForm,
    InviteAcceptForm,
    OrganizationChangeForm,
    OrganizationCreateForm,
    OrganizationDirectoryForm,
    OrganizationInviteForm,
    SolicitationOrganizationForm,
)
from commcare_connect.organization.models import Contact, Organization, OrganizationInvite, UserOrganizationMembership
from commcare_connect.organization.tables import (
    ContactDirectoryTable,
    OrganizationDirectoryTable,
    OrgMemberTable,
    PendingInviteTable,
    SolicitationDirectoryTable,
)
from commcare_connect.organization.tasks import export_contacts, export_organizations, send_org_invite
from commcare_connect.program.utils import AccessLevel, org_access_level_from_request
from commcare_connect.solicitation.models import Solicitation, SolicitationReviewer
from commcare_connect.users.helpers import remember_organization
from commcare_connect.users.models import User
from commcare_connect.utils.celery import download_export_file, render_export_status
from commcare_connect.utils.middleware import is_safe_redirect_url
from commcare_connect.utils.security_log import log_denied_as_not_found
from commcare_connect.utils.tables import get_validated_page_size

MANAGING_API_KEYS_URL = (
    "https://dimagi.atlassian.net/wiki/spaces/connectpublic/pages/4522541061/Managing+API+keys+for+an+Opportunity"
)


@login_required
def organization_create(request: HttpRequest) -> HttpResponse:
    form = OrganizationCreateForm(data=request.POST or None, user=request.user)

    if form.is_valid():
        form.instance.created_by = request.user.email
        org = form.save()
        if form.cleaned_data.get("skip_membership"):
            return redirect("organization:home", org.slug)
        org.members.add(request.user, through_defaults={"role": UserOrganizationMembership.Role.ADMIN})
        # Set when another flow sent the user here to create an organization, such as applying to a solicitation.
        next_url = request.GET.get("next", "")
        # A path only: redirect() would try a bare word as a URL pattern name.
        if next_url.startswith("/") and is_safe_redirect_url(request=request, url=next_url):
            remember_organization(request=request, organization=org)
            return HttpResponseRedirect(next_url)
        return redirect("opportunity:list", org.slug)

    return render(request, "organization/organization_create.html", context={"form": form})


@login_required
@require_GET
def context_selector_tree(request: HttpRequest) -> JsonResponse:
    """Organizations, programs and opportunities for the header's context selector."""
    return JsonResponse({"organizations": selector_tree(request.user)})


@login_required
def no_organization(request):
    """Landing page for users who don't belong to any organization yet."""
    if request.user.memberships.exists():
        return redirect("users:redirect")

    return render(request, "organization/no_organization.html")


@org_profile_edit_access_required
def organization_home(request, org_slug):
    org = get_object_or_404(Organization, slug=org_slug)

    form = None
    invite_form = OrganizationInviteForm(organization=org)
    if request.method == "POST":
        form = OrganizationChangeForm(request.POST, instance=org, user=request.user)
        if form.is_valid():
            messages.success(request, gettext("Organization details saved!"))
            form.save()
            return redirect("organization:home", org_slug)

    if not form:
        form = OrganizationChangeForm(instance=org, user=request.user)

    return render(
        request,
        "organization/organization_home.html",
        {
            "organization": org,
            "form": form,
            "invite_form": invite_form,
            "member_count": org.memberships.count(),
            # Org settings managers reach this page without admin access to the member endpoints.
            "can_manage_members": org_access_level_from_request(request) >= AccessLevel.ADMIN,
        },
    )


@api_view(["POST"])
@org_admin_access_required
def add_members_form(request, org_slug):
    org = get_object_or_404(Organization, slug=org_slug)
    form = OrganizationInviteForm(request.POST or None, organization=org)

    if form.is_valid():
        invite = OrganizationInvite.send_invite(
            organization=org,
            email=form.cleaned_data["email"],
            role=form.cleaned_data["role"],
            invited_by=request.user,
        )
        if invite is None:
            messages.warning(
                request,
                gettext("An invite was just sent to {email}. Try again in a few minutes.").format(
                    email=form.cleaned_data["email"]
                ),
            )
        else:
            send_org_invite(invite_id=invite.pk)
            messages.success(request, gettext("Invite sent to {email}.").format(email=form.cleaned_data["email"]))
    else:
        error = next(iter(form.errors.values()))[0] if form.errors else gettext("Unable to send invite.")
        messages.error(request, error)
    url = reverse("organization:home", args=(org_slug,)) + "?active_tab=members"
    return redirect(url)


@api_view(["POST"])
@org_admin_access_required
def remove_members(request, org_slug):
    membership_ids = request.POST.getlist("membership_ids")
    base_url = reverse("organization:home", args=(org_slug,))
    query_params = urlencode({"active_tab": "members"})
    redirect_url = f"{base_url}?{query_params}"

    if str(request.org_membership.id) in membership_ids:
        messages.error(request, message=gettext("You cannot remove yourself from the organization."))
        return redirect(redirect_url)

    memberships = UserOrganizationMembership.objects.filter(
        pk__in=membership_ids, organization__slug=org_slug
    ).select_related("user", "organization")
    blocking_messages = api_key_removal_blocks(memberships)
    for message in blocking_messages:
        messages.error(request, message=message)
    if blocking_messages:
        return redirect(redirect_url)

    if membership_ids:
        # Reviewers are picked from the organization's members, so a removed member leaves its review teams.
        SolicitationReviewer.objects.filter(
            solicitation__organization=request.org, user__in=memberships.values("user")
        ).delete()
        memberships.delete()
        messages.success(request, message=gettext("Selected members have been removed from the organization."))

    return redirect(redirect_url)


def api_key_removal_blocks(memberships):
    """One message per member whose removal would leave opportunities with an API key no one here manages."""
    blocks = []
    for membership in memberships:
        opportunities = opportunities_orphaned_by_removal(membership)
        if opportunities:
            blocks.append(
                format_html(
                    gettext(
                        "{name} can't be removed because their HQ API key is used by these opportunities: "
                        "{opportunities}. Replace the API key on each one first. "
                        "{link_start}Learn how to replace an API key{link_end}."
                    ),
                    name=membership.user.name or str(membership.user),
                    opportunities=_opportunity_edit_links(membership.organization.slug, opportunities),
                    link_start=format_html(
                        '<a href="{}" target="_blank" rel="noopener" class="underline">', MANAGING_API_KEYS_URL
                    ),
                    link_end=mark_safe("</a>"),
                )
            )
    return blocks


def _opportunity_edit_links(org_slug, opportunities):
    """Each opportunity's name, linked to the Edit page where its API key is replaced."""
    return format_html_join(
        ", ",
        '<a href="{}" class="underline">{}</a>',
        (
            (reverse("opportunity:edit", args=(org_slug, opportunity.opportunity_id)), opportunity.name)
            for opportunity in opportunities
        ),
    )


def accept_invite(request, org_slug, token):
    invite = get_object_or_404(OrganizationInvite, token=token, organization__slug=org_slug)

    if invite.status != OrganizationInvite.Status.INVITED or invite.is_expired:
        return _reject_invalid_invite(request, invite)

    if request.user.is_authenticated:
        return _accept_invite_for_authenticated_user(request, invite, org_slug)

    if User.objects.filter(email__iexact=invite.email).exists():
        return _redirect_existing_user_to_login(request, invite)

    return _accept_invite_for_new_user(request, invite, org_slug)


def _reject_invalid_invite(request, invite):
    if invite.status == OrganizationInvite.Status.REVOKED:
        messages.error(
            request, gettext("This invitation has been revoked. Contact an admin if you believe this is an error.")
        )
    elif invite.status == OrganizationInvite.Status.ACCEPTED:
        messages.error(
            request, gettext("This invitation has already been accepted. Log in to access the organization.")
        )
    else:
        messages.error(request, gettext("This invitation has expired. Ask an admin to send you a new one."))
    return redirect("account_login")


def _accept_invite_for_authenticated_user(request, invite, org_slug):
    if request.user.email and request.user.email.lower() == invite.email.lower():
        invite.accept(request.user)
        messages.success(request, gettext("You've joined {org}.").format(org=invite.organization.name))
        return redirect("opportunity:list", org_slug)

    messages.error(
        request,
        gettext("This invitation was sent to {email}. Log in with that email to accept it.").format(
            email=invite.email
        ),
    )
    return redirect("opportunity:list", org_slug)


def _redirect_existing_user_to_login(request, invite):
    messages.info(
        request, gettext("You've been invited to join {org}. Log in to accept.").format(org=invite.organization.name)
    )
    login_url = reverse("account_login") + "?" + urlencode({"next": request.path})
    return redirect(login_url)


def _accept_invite_for_new_user(request, invite, org_slug):
    adapter = get_adapter(request)
    new_user = User(email=invite.email)
    adapter.populate_username(request, new_user)
    form = InviteAcceptForm(user=new_user, data=request.POST or None)

    if request.method == "POST" and form.is_valid():
        adapter.stash_verified_email(request, invite.email)
        form.save()
        setup_user_email(request, new_user, [])
        invite.accept(new_user)
        return complete_signup(
            request,
            new_user,
            allauth_account_settings.EMAIL_VERIFICATION,
            reverse("opportunity:list", args=(org_slug,)),
        )

    return render(request, "organization/accept_invite.html", {"form": form, "invite": invite})


@api_view(["POST"])
@org_admin_access_required
def reinvite(request, org_slug, invite_id):
    invite = get_object_or_404(
        OrganizationInvite, pk=invite_id, organization__slug=org_slug, status=OrganizationInvite.Status.INVITED
    )
    new_invite = OrganizationInvite.send_invite(
        organization=invite.organization,
        email=invite.email,
        role=invite.role,
        invited_by=request.user,
    )
    if new_invite is None:
        messages.warning(
            request,
            gettext("An invite was just sent to {email}. Try again in a few minutes.").format(email=invite.email),
        )
    else:
        send_org_invite(invite_id=new_invite.pk)
        messages.success(request, gettext("New invite sent to {email}.").format(email=new_invite.email))
    return _render_pending_invites(request)


@api_view(["POST"])
@org_admin_access_required
def revoke_invite(request, org_slug, invite_id):
    invite = get_object_or_404(
        OrganizationInvite, pk=invite_id, organization__slug=org_slug, status=OrganizationInvite.Status.INVITED
    )
    invite.status = OrganizationInvite.Status.REVOKED
    invite.modified_by = request.user.email
    invite.save(update_fields=["status", "modified_by", "date_modified"])
    messages.success(request, gettext("Invite to {email} revoked.").format(email=invite.email))
    return _render_pending_invites(request)


@require_GET
@org_admin_access_required
def org_member_table(request, org_slug=None):
    members = UserOrganizationMembership.objects.filter(organization=request.org)
    table = OrgMemberTable(members)
    RequestConfig(request, paginate={"per_page": get_validated_page_size(request)}).configure(table)
    return render(request, "components/tables/table.html", {"table": table})


@require_GET
@org_admin_access_required
def org_pending_invites_table(request, org_slug=None):
    return _render_pending_invites(request)


def _render_pending_invites(request):
    invites = [
        invite
        for invite in OrganizationInvite.objects.filter(
            organization=request.org, status=OrganizationInvite.Status.INVITED
        ).order_by("-date_modified")
        if not invite.is_expired
    ]
    table = PendingInviteTable(invites)
    RequestConfig(request, paginate={"per_page": get_validated_page_size(request)}).configure(table)
    return render(request, "organization/pending_invites_table.html", {"table": table})


class LLODirectoryAccessMixin(LoginRequiredMixin, UserPassesTestMixin):
    raise_exception = True

    def test_func(self):
        return self.request.user.can_access_organization_directory


class LLODirectoryListView(LLODirectoryAccessMixin, SingleTableMixin, FilterView):
    """A filtered, paginated directory table under the directory's tab bar."""

    tab_title = None
    tab_url_name = None
    # The URL name of the view starting the listing's export, if it has one.
    export_url_name = None

    def get_paginate_by(self, table_data):
        return get_validated_page_size(self.request)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "organizations_count": OrganizationFilterSet(queryset=Organization.objects.all()).qs.count(),
                "contacts_count": ContactFilterSet(queryset=Contact.objects.all()).qs.count(),
                "result_count": context["table"].paginator.count,
                "path": [
                    {"title": gettext("Admin"), "url": reverse("users:internal_features")},
                    {"title": self.tab_title, "url": reverse(self.tab_url_name)},
                ],
            }
        )
        # The Solicitations tab, and so its count, only shows while the switch is on.
        if switch_is_active(SOLICITATIONS):
            context["solicitations_count"] = SolicitationDirectoryFilterSet(
                queryset=Solicitation.objects.all()
            ).qs.count()
        if self.export_url_name:
            context.update(self._export_context())
        return context

    def _export_context(self):
        task_id = self.request.GET.get("export_task_id")
        return {
            "export_form": ExportFormatForm(),
            "export_url": reverse(self.export_url_name),
            "export_status_url": reverse("organization_directory:export_status", args=(task_id,)) if task_id else None,
        }


class OrganizationListView(LLODirectoryListView):
    table_class = OrganizationDirectoryTable
    filterset_class = OrganizationFilterSet
    template_name = "organization/directory/organization_list.html"
    tab_title = gettext_lazy("Organizations")
    tab_url_name = "organization_directory:list"
    export_url_name = "organization_directory:organization_export"

    def get_queryset(self):
        return Organization.objects.prefetch_related("countries", "primary_sectors").order_by("-date_created")


class ContactListView(LLODirectoryListView):
    table_class = ContactDirectoryTable
    filterset_class = ContactFilterSet
    template_name = "organization/directory/contact_list.html"
    tab_title = gettext_lazy("Contacts")
    tab_url_name = "organization_directory:contacts"
    export_url_name = "organization_directory:contact_export"

    def get_queryset(self):
        return Contact.objects.select_related("organization").order_by("name")


class SolicitationDirectoryListView(WaffleSwitchMixin, LLODirectoryListView):
    """The LLO Directory's Solicitations tab."""

    waffle_switch = SOLICITATIONS
    table_class = SolicitationDirectoryTable
    filterset_class = SolicitationDirectoryFilterSet
    template_name = "organization/directory/solicitation_list.html"
    tab_title = gettext_lazy("Solicitations")
    tab_url_name = "organization_directory:solicitations"

    def get_queryset(self):
        return Solicitation.objects.select_related("organization", "program").order_by("-date_created")


class LLODirectoryFormMixin(LLODirectoryAccessMixin):
    """Serves an add/edit form as a modal fragment to htmx; other requests are sent to `list_url_name`."""

    list_url_name = None
    success_message = None

    def get(self, request, *args, **kwargs):
        if not request.htmx:
            return redirect(self.get_return_url())
        return super().get(request, *args, **kwargs)

    def get_return_url(self):
        """The `next` URL when it is a directory URL on this host, otherwise the `list_url_name` listing."""
        next_url = self.request.GET.get("next", "")
        if next_url.startswith(reverse("organization_directory:list")) and url_has_allowed_host_and_scheme(
            next_url, allowed_hosts={self.request.get_host()}
        ):
            return next_url
        return reverse(self.list_url_name)

    def form_valid(self, form):
        if not form.instance.pk:
            form.instance.created_by = self.request.user.email
        form.instance.modified_by = self.request.user.email
        self.object = form.save()
        messages.success(self.request, self.success_message.format(name=self.object.name))
        return HttpResponse(headers={"HX-Redirect": self.get_return_url()})


class OrganizationDirectoryFormMixin(LLODirectoryFormMixin):
    model = Organization
    form_class = OrganizationDirectoryForm
    template_name = "organization/directory/organization_form.html"
    slug_field = "slug"
    list_url_name = "organization_directory:list"


class OrganizationCreateView(OrganizationDirectoryFormMixin, CreateView):
    # Does not make the requesting user a member of the new organization.
    success_message = gettext_lazy("Organization {name} added.")


class OrganizationUpdateView(OrganizationDirectoryFormMixin, UpdateView):
    success_message = gettext_lazy("Organization {name} updated.")


class ContactFormMixin(LLODirectoryFormMixin):
    model = Contact
    slug_field = "contact_id"
    slug_url_kwarg = "contact_id"
    form_class = ContactForm
    template_name = "organization/directory/contact_form.html"
    list_url_name = "organization_directory:contacts"


class ContactCreateView(ContactFormMixin, CreateView):
    success_message = gettext_lazy("Contact {name} added.")


class ContactUpdateView(ContactFormMixin, UpdateView):
    success_message = gettext_lazy("Contact {name} updated.")


class SolicitationDirectoryCreateView(WaffleSwitchMixin, LLODirectoryFormMixin, FormView):
    """Asks which organization posts a new solicitation, then sends staff to that organization's solicitation form."""

    waffle_switch = SOLICITATIONS
    form_class = SolicitationOrganizationForm
    template_name = "organization/directory/solicitation_form.html"
    list_url_name = "organization_directory:solicitations"

    def form_valid(self, form):
        url = reverse("solicitation:create", args=[form.cleaned_data["organization"].slug])
        return HttpResponse(headers={"HX-Redirect": url})


class ContactPocWarningView(LLODirectoryAccessMixin, View):
    """Warns, as a contact form fragment, which main point of contact the form's choices would replace."""

    http_method_names = ["get"]

    def get(self, request):
        form = ContactPocChangeForm(request.GET)
        main_poc_to_replace = form.main_poc_to_replace()
        context = {"main_poc_to_replace": main_poc_to_replace, "name": form.cleaned_data.get("name", "")}
        return render(request, "organization/directory/poc_change_warning.html", context)


class ContactArchiveView(LLODirectoryAccessMixin, SingleObjectMixin, View):
    model = Contact
    slug_field = "contact_id"
    slug_url_kwarg = "contact_id"
    http_method_names = ["post"]
    is_archived = True
    success_message = gettext_lazy("Contact {name} archived.")

    def post(self, request, *args, **kwargs):
        contact = self.get_object()
        contact.is_archived = self.is_archived
        if contact.is_archived:
            # An archived contact can't be the point of contact, so the organization is left without one.
            contact.is_main_poc = False
        contact.modified_by = request.user.email
        contact.save(update_fields=["is_archived", "is_main_poc", "modified_by", "date_modified"])
        messages.success(request, self.success_message.format(name=contact.name))
        return redirect(f"{reverse('organization_directory:contacts')}?{request.GET.urlencode()}")


class ContactRestoreView(ContactArchiveView):
    is_archived = False
    success_message = gettext_lazy("Contact {name} restored.")


class DirectoryExportView(LLODirectoryAccessMixin, View):
    """Starts exporting a listing, filtered as the request's query string says, and returns to the listing."""

    http_method_names = ["post"]
    task = None
    list_url_name = None

    def post(self, request, *args, **kwargs):
        form = ExportFormatForm(data=request.POST)
        if not form.is_valid():
            return HttpResponseBadRequest(gettext("Unsupported export format."))
        export_format = form.cleaned_data["format"]
        task_id = str(uuid.uuid4())
        transaction.on_commit(
            partial(
                self.task.apply_async,
                args=(request.GET.urlencode(), request.user.pk, export_format),
                task_id=task_id,
            )
        )
        filters = request.GET.copy()
        filters["export_task_id"] = task_id
        return redirect(f"{reverse(self.list_url_name)}?{filters.urlencode()}")


class OrganizationExportView(DirectoryExportView):
    task = export_organizations
    list_url_name = "organization_directory:list"


class ContactExportView(DirectoryExportView):
    task = export_contacts
    list_url_name = "organization_directory:contacts"


class DirectoryExportStatusView(LLODirectoryAccessMixin, View):
    """Shows the progress of any directory export, to the user who started it."""

    http_method_names = ["get"]

    def get(self, request, task_id):
        try:
            return render_export_status(
                request,
                task_id=task_id,
                download_url=reverse("organization_directory:export_download", args=(task_id,)),
                export_status_url=reverse("organization_directory:export_status", args=(task_id,)),
                ownership_check=lambda request, task_meta: _check_export_requester(
                    request, task_meta.get("args") or []
                ),
            )
        except Http404:
            # htmx doesn't swap in an error response, so a 404 would leave the listing's loading
            # spinner in place for good. Someone else's export is answered with a notice instead.
            return render(
                request,
                "organization/directory/export_unavailable.html",
                {"listing_url": reverse("organization_directory:list")},
            )


class DirectoryExportDownloadView(LLODirectoryAccessMixin, View):
    """Serves any directory export's file, to the user who started it."""

    http_method_names = ["get"]

    def get(self, request, task_id):
        task = AsyncResult(task_id)
        _check_export_requester(request, task.args or [])
        # The export tasks save files named "<listing>-<uuid>.<format>", e.g. "contacts-….csv".
        saved_name = task.result if isinstance(task.result, str) else ""
        listing = saved_name.split("-", 1)[0] or "export"
        return download_export_file(task_id=task_id, filename_without_ext=f"{listing}_{date.today().isoformat()}")


def _check_export_requester(request, task_args):
    """Raises 404 unless the export task's arguments name the requesting user."""
    if len(task_args) < 2 or task_args[1] != request.user.pk:
        log_denied_as_not_found()
        raise Http404()
