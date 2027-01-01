from django import forms
from django.contrib import admin, messages
from django.contrib.admin.models import DELETION, LogEntry
from django.contrib.admin.options import get_content_type_for_model
from django.core.exceptions import PermissionDenied
from django.db.models import QuerySet
from django.template.response import TemplateResponse
from django.utils.translation import gettext_lazy as _

from commcare_connect.organization.merge import (
    HANDLED_RELATIONS,
    MergeNotAllowed,
    merge_organizations,
    relation_counts,
)
from commcare_connect.organization.models import (
    Contact,
    ContactEvent,
    Organization,
    OrganizationCountryEvent,
    OrganizationEvent,
    OrganizationInvite,
    OrganizationPrimarySectorEvent,
    UserOrganizationMembership,
)
from commcare_connect.users.forms import AdminOrganizationForm
from commcare_connect.utils.admin import AuditEventAdmin, ChangedFieldsMixin, audited_object

MERGE_ACTION = "merge_workspaces"

PROFILE_FIELDS = [
    ("Name", "name"),
    ("Slug", "slug"),
    ("Program manager", "program_manager"),
    ("Funder", "funder"),
    ("Created", "date_created"),
    ("Created by", "created_by"),
]


def workspace_label(organization: Organization) -> str:
    return f"{organization.name} ({organization.slug})"


def merge_preview(source: Organization, target: Organization) -> dict:
    """Side-by-side comparison of the two selected organizations, in the column order the page renders."""
    organizations = [source, target]
    counts = [relation_counts(organization) for organization in organizations]
    return {
        "column_headers": [workspace_label(organization) for organization in organizations],
        "profile_rows": [
            (label, [getattr(organization, field) for organization in organizations])
            for label, field in PROFILE_FIELDS
        ],
        "count_rows": [(label, [count[label] for count in counts]) for label in sorted(HANDLED_RELATIONS)],
        "flag_names": [sorted(organization.flag_set.values_list("name", flat=True)) for organization in organizations],
    }


class OrganizationMergeForm(forms.Form):
    """Picks which of the two selected organizations survives the merge."""

    target = forms.ModelChoiceField(
        queryset=Organization.objects.none(),
        widget=forms.RadioSelect,
        empty_label=None,
        label="Organization to keep",
    )

    def __init__(self, *args, selected: QuerySet, **kwargs):
        super().__init__(*args, **kwargs)
        self.selected = selected
        # Scoping the queryset to the reviewed pair is what rejects a forged target.
        self.fields["target"].queryset = selected
        self.fields["target"].label_from_instance = workspace_label

    def source_and_target(self) -> tuple[Organization, Organization]:
        target = self.cleaned_data["target"]
        source = next(org for org in self.selected if org.pk != target.pk)
        return source, target


class UserOrganizationMembershipInline(admin.TabularInline):
    list_display = ["organization", "user", "role"]
    model = UserOrganizationMembership


@admin.register(Contact)
class ContactAdmin(admin.ModelAdmin):
    list_display = ["name", "organization", "title", "email", "phone", "is_main_poc", "is_archived"]
    list_filter = ["is_main_poc", "is_archived"]
    search_fields = ["name", "email", "organization__name"]
    autocomplete_fields = ["organization"]


@admin.register(OrganizationInvite)
class OrganizationInviteAdmin(admin.ModelAdmin):
    exclude = ["token"]
    list_display = ["email", "organization", "role", "status", "invited_by", "date_created", "date_modified"]
    list_filter = ["status", "role"]
    search_fields = ["email", "organization__name"]
    autocomplete_fields = ["organization", "invited_by"]


@admin.register(Organization)
class OrganizationAdmin(admin.ModelAdmin):
    form = AdminOrganizationForm
    list_display = [
        "name",
        "short_name",
        "slug",
        "status",
        "created_by",
        "program_manager",
        "funder",
        "verified",
        "is_test",
    ]
    search_fields = ["name"]
    ordering = ["name"]
    inlines = [UserOrganizationMembershipInline]
    list_filter = ["status", "program_manager", "funder"]
    actions = [MERGE_ACTION]

    def formfield_for_manytomany(self, db_field, request, **kwargs):
        # Without this, countries and primary sectors don't appear on the admin form at all: the
        # admin drops any many-to-many field with an explicit through model, because it can't fill in
        # extra columns on the through rows. OrganizationCountry and OrganizationPrimarySector have no
        # extra columns, so this gives both fields back their default form field.
        if db_field.name in ("countries", "primary_sectors"):
            return db_field.formfield(**kwargs)
        return super().formfield_for_manytomany(db_field, request, **kwargs)

    def get_actions(self, request):
        actions = super().get_actions(request)
        if not request.user.is_superuser:
            actions.pop(MERGE_ACTION, None)
        return actions

    @admin.action(description="Merge selected organizations (irreversible)")
    def merge_workspaces(self, request, queryset):
        if not request.user.is_superuser:
            raise PermissionDenied

        selected = queryset.order_by("pk")
        if selected.count() != 2:
            self.message_user(request, "Select exactly two organizations to merge.", messages.WARNING)
            return None

        confirming = "confirm" in request.POST
        form = OrganizationMergeForm(request.POST if confirming else None, selected=selected)
        if confirming and form.is_valid():
            return self._merge(request, *form.source_and_target())
        return self._confirmation_page(request, selected, form)

    def _merge(self, request, source: Organization, target: Organization):
        # Captured up front: ``source.delete()`` clears the instance's pk, and the log entry needs it.
        source_pk, source_repr = source.pk, str(source)
        try:
            summary = merge_organizations(source, target, merged_by=request.user)
        except MergeNotAllowed as error:
            self.message_user(request, str(error), messages.ERROR)
            return None

        LogEntry.objects.log_action(
            user_id=request.user.pk,
            content_type_id=get_content_type_for_model(target).pk,
            object_id=source_pk,
            object_repr=source_repr,
            action_flag=DELETION,
        )
        self.log_change(request, target, f"Merged organization {summary.source_slug} into this one")
        self.message_user(
            request,
            f"Merged {summary.source_slug} into {summary.target_slug}. {summary}",
            messages.SUCCESS,
        )
        return None

    def _confirmation_page(self, request, selected: QuerySet, form: OrganizationMergeForm) -> TemplateResponse:
        organizations = list(selected)
        context = {
            **self.admin_site.each_context(request),
            **merge_preview(*organizations),
            "title": "Merge organizations",
            "opts": self.model._meta,
            "media": self.media + form.media,
            "form": form,
            "action": MERGE_ACTION,
            "selected_pks": [organization.pk for organization in organizations],
        }
        return TemplateResponse(request, "admin/organization/merge_confirmation.html", context)


class OrganizationAuditEventAdmin(AuditEventAdmin):
    """Read-only history of this app's records, listing events whose record has since been deleted."""

    readonly_fields = ("changed_by", "changed_by_email")
    prefetched_relations = ()

    def get_queryset(self, request):
        # Prefetched rather than joined with select_related: these foreign keys aren't nullable, so Django
        # would use an INNER JOIN, and they have no database constraint, so the row they point at can be
        # deleted. The join would then silently drop that row's events from the list.
        return super().get_queryset(request).prefetch_related(*self.prefetched_relations)


@admin.register(OrganizationEvent)
class OrganizationEventAdmin(ChangedFieldsMixin, OrganizationAuditEventAdmin):
    list_display = ("pgh_created_at", "organization", "pgh_label", "changed_by")
    list_filter = ("pgh_label", ("pgh_obj", admin.RelatedOnlyFieldListFilter))
    search_fields = ("name", "short_name")
    prefetched_relations = ("pgh_obj",)

    organization = audited_object("pgh_obj", _("Organization"))


@admin.register(ContactEvent)
class ContactEventAdmin(ChangedFieldsMixin, OrganizationAuditEventAdmin):
    # `organization` is snapshotted on the event, so it still resolves after the contact is deleted.
    list_display = ("pgh_created_at", "contact", "organization", "pgh_label", "changed_by")
    list_filter = ("pgh_label", ("organization", admin.RelatedOnlyFieldListFilter))
    search_fields = ("name", "email", "organization__name")
    prefetched_relations = ("pgh_obj", "organization")

    contact = audited_object("pgh_obj", _("Contact"))


# `organization` and the country or sector are snapshotted on these events, so unlike pgh_obj they
# still resolve for a delete, when the through row they described is gone.
@admin.register(OrganizationCountryEvent)
class OrganizationCountryEventAdmin(OrganizationAuditEventAdmin):
    list_display = ("pgh_created_at", "organization", "country", "pgh_label", "changed_by")
    list_filter = ("pgh_label", ("organization", admin.RelatedOnlyFieldListFilter))
    search_fields = ("organization__name", "country__name")
    prefetched_relations = ("organization", "country")


@admin.register(OrganizationPrimarySectorEvent)
class OrganizationPrimarySectorEventAdmin(OrganizationAuditEventAdmin):
    list_display = ("pgh_created_at", "organization", "primary_sector", "pgh_label", "changed_by")
    list_filter = ("pgh_label", ("organization", admin.RelatedOnlyFieldListFilter))
    search_fields = ("organization__name", "primary_sector__name")
    prefetched_relations = ("organization", "primary_sector")
