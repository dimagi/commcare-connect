import django_tables2 as tables
from django.template.loader import render_to_string
from django.utils.functional import lazy
from django.utils.safestring import SafeString
from django.utils.translation import gettext_lazy as _
from django_tables2 import columns

from commcare_connect.opportunity.tables import STAT_COLUMN_ATTRS
from commcare_connect.organization.models import (
    ORGANIZATION_STATUS_DEFINITIONS,
    Contact,
    Organization,
    OrganizationInvite,
    PrimarySector,
    UserOrganizationMembership,
)
from commcare_connect.solicitation.models import Solicitation
from commcare_connect.utils.tables import (
    DMYTColumn,
    IndexColumn,
    ManagedOptionTable,
    SpreadsheetSafeColumn,
    order_empty_last,
    select_column,
)

ACTION_COLUMN_ATTRS = {"th": {"class": "col-action"}, "td": {"class": "col-action"}}
ROLE_BADGE_TEMPLATE = "organization/role_badge.html"


class OrgMemberTable(tables.Table):
    select = select_column(
        td_extra={":disabled": lambda record: f"currentUserMembershipId === '{record.pk}'"},
    )
    use_view_url = True
    index = IndexColumn()
    user = columns.Column(verbose_name=_("Member"), accessor="user__email")
    role = columns.TemplateColumn(verbose_name=_("Role"), template_name=ROLE_BADGE_TEMPLATE)
    accepted_at = DMYTColumn(verbose_name=_("Accepted On"))

    class Meta:
        model = UserOrganizationMembership
        fields = ("role", "user", "accepted_at")
        sequence = ("select", "index", "user", "role", "accepted_at")


class PendingInviteTable(tables.Table):
    # This table is rendered as an htmx fragment, so sort links must be built from the
    # hosting page's URL (the referer) rather than from the fragment endpoint's own path.
    use_view_url = True
    index = IndexColumn()
    email = tables.Column(verbose_name=_("Email"))
    role = columns.TemplateColumn(verbose_name=_("Role"), template_name=ROLE_BADGE_TEMPLATE)
    date_modified = DMYTColumn(verbose_name=_("Invited on"))
    expiry_date = DMYTColumn(verbose_name=_("Expires on"), orderable=False)
    actions = columns.TemplateColumn(
        verbose_name="",
        orderable=False,
        attrs=ACTION_COLUMN_ATTRS,
        template_name="organization/pending_invite_actions.html",
    )

    class Meta:
        model = OrganizationInvite
        fields = ("email", "role", "date_modified")
        sequence = ("index", "email", "role", "date_modified", "expiry_date", "actions")
        empty_text = _("No pending invites.")
        # The organization page hosts this table alongside OrgMemberTable and feeds both
        # from one query string, so prefix these params to keep sorting and paging
        # on the two tables independent.
        prefix = "invites-"


def _status_column_header():
    definitions_html = render_to_string(
        "organization/directory/status_definitions.html",
        {"definitions": ORGANIZATION_STATUS_DEFINITIONS.items()},
    )
    return render_to_string("organization/directory/status_header.html", {"definitions_html": definitions_html})


# Lists of countries, regions and sectors wrap rather than widening the table.
WRAPPING_COLUMN_ATTRS = {"td": {"class": "whitespace-normal"}}


class DirectoryTable(tables.Table):
    """A table of an LLO Directory listing."""

    # Rendered with the page rather than fetched by htmx, so sort links build on this request's URL
    # instead of the referer's.
    use_view_url = False


class OrganizationDirectoryTable(DirectoryTable):
    name = columns.Column(verbose_name=_("Name"))
    status = columns.TemplateColumn(
        # Lazy so the template isn't rendered at import time.
        verbose_name=lazy(_status_column_header, SafeString)(),
        template_name="organization/directory/status_badge.html",
        extra_context=lambda record: {"status": record.status},
    )
    countries = columns.ManyToManyColumn(verbose_name=_("Countries"), attrs=WRAPPING_COLUMN_ATTRS)
    # Free text listing several regions, so it sorts no more meaningfully than countries.
    regions = columns.Column(verbose_name=_("Regions"), attrs=WRAPPING_COLUMN_ATTRS, orderable=False)
    primary_sectors = columns.ManyToManyColumn(verbose_name=_("Primary Sectors"), attrs=WRAPPING_COLUMN_ATTRS)
    # Team size is stored as a bracket ("11-50"), which doesn't sort meaningfully as text.
    team_size = columns.Column(verbose_name=_("Org Team Size"), orderable=False)
    flws_managed = columns.Column(verbose_name=_("FLWs Managed"))
    actions = columns.TemplateColumn(
        verbose_name=_("Actions"),
        template_name="organization/directory/row_actions.html",
        orderable=False,
        empty_values=(),
    )

    class Meta:
        model = Organization
        fields = ("name", "status", "countries", "regions", "primary_sectors", "team_size", "flws_managed")
        sequence = (*fields, "actions")
        default = "—"
        empty_text = _("No organizations found.")

    def order_flws_managed(self, queryset, is_descending):
        # Organizations that haven't said how many FLWs they manage sort last.
        return order_empty_last(queryset=queryset, field="flws_managed", is_descending=is_descending)


class ContactDirectoryTable(DirectoryTable):
    name = columns.Column(verbose_name=_("Name"))
    organization = columns.Column(verbose_name=_("Organization"), accessor="organization__name")
    organization_status = columns.TemplateColumn(
        verbose_name=lazy(_status_column_header, SafeString)(),
        accessor="organization__status",
        template_name="organization/directory/status_badge.html",
        extra_context=lambda record: {"status": record.organization.status},
    )
    title = columns.Column(verbose_name=_("Role / Title"))
    is_main_poc = columns.TemplateColumn(
        verbose_name=_("Point of Contact"),
        template_name="organization/directory/main_poc_badge.html",
        orderable=False,
    )
    email = columns.TemplateColumn(verbose_name=_("Email"), template_name="organization/directory/email_link.html")
    phone = columns.Column(verbose_name=_("Phone"), orderable=False)
    active = columns.Column(verbose_name=_("Active"), accessor="is_archived")
    actions = columns.TemplateColumn(
        verbose_name=_("Actions"),
        template_name="organization/directory/contact_row_actions.html",
        orderable=False,
        empty_values=(),
    )

    class Meta:
        model = Contact
        fields = ("name", "organization", "organization_status", "title", "is_main_poc", "email", "phone", "active")
        sequence = (*fields, "actions")
        default = "—"
        empty_text = _("No contacts found.")

    def render_active(self, value):
        return _("No") if value else _("Yes")


# The date headers are longer than the dates under them, so they wrap rather than widen the table.
WRAPPING_HEADER_ATTRS = {"th": {"class": "whitespace-normal"}}


class SolicitationDirectoryTable(DirectoryTable):
    organization = columns.Column(
        verbose_name=_("Organization"), accessor="organization__name", attrs=WRAPPING_COLUMN_ATTRS
    )
    program = columns.Column(verbose_name=_("Program"), accessor="program__name", attrs=WRAPPING_COLUMN_ATTRS)
    title = columns.Column(verbose_name=_("Title"), attrs=WRAPPING_COLUMN_ATTRS)
    type = columns.Column(verbose_name=_("Type"))
    status = columns.TemplateColumn(verbose_name=_("Status"), template_name="solicitation/status_badge.html")
    public = columns.Column(verbose_name=_("Public"))
    expected_start_date = DMYTColumn(verbose_name=_("Expected Start Date"), attrs=WRAPPING_HEADER_ATTRS)
    expected_end_date = DMYTColumn(verbose_name=_("Expected End Date"), attrs=WRAPPING_HEADER_ATTRS)
    application_deadline = DMYTColumn(verbose_name=_("Application Deadline"), attrs=WRAPPING_HEADER_ATTRS)
    actions = columns.TemplateColumn(
        verbose_name=_("Actions"),
        template_name="organization/directory/solicitation_row_actions.html",
        orderable=False,
        empty_values=(),
    )

    class Meta:
        model = Solicitation
        fields = (
            "organization",
            "program",
            "title",
            "type",
            "status",
            "public",
            "expected_start_date",
            "expected_end_date",
            "application_deadline",
        )
        sequence = (*fields, "actions")
        default = "—"
        empty_text = _("No solicitations found.")

    def render_type(self, record):
        # EOI or RFP; the full names would widen the table.
        return Solicitation.Type(record.type).name

    def render_public(self, value):
        return _("Yes") if value else _("No")


class ContactExportTable(tables.Table):
    name = SpreadsheetSafeColumn(verbose_name=_("Contact Name"))
    organization = SpreadsheetSafeColumn(verbose_name=_("Organization"), accessor="organization__name")
    title = SpreadsheetSafeColumn(verbose_name=_("Role / Title"))
    is_main_poc = columns.Column(verbose_name=_("Main Point of Contact"))
    email = SpreadsheetSafeColumn(verbose_name=_("Email"))
    phone = SpreadsheetSafeColumn(verbose_name=_("Phone"))
    notes = SpreadsheetSafeColumn(verbose_name=_("Notes"))

    def value_is_main_poc(self, value):
        return _("Yes") if value else _("No")


class OrganizationExportTable(tables.Table):
    name = SpreadsheetSafeColumn(verbose_name=_("Name"))
    short_name = SpreadsheetSafeColumn(verbose_name=_("Short Name"))
    status = columns.Column(verbose_name=_("Status"))
    countries = columns.ManyToManyColumn(verbose_name=_("Countries of Operation"))
    regions = SpreadsheetSafeColumn(verbose_name=_("Regions / States of Operation"))
    primary_sectors = columns.ManyToManyColumn(verbose_name=_("Primary Sector(s)"))
    year_of_establishment = columns.Column(verbose_name=_("Year of Establishment"))
    has_used_connect = columns.BooleanColumn(verbose_name=_("Has Used Connect"))
    team_size = columns.Column(verbose_name=_("Org Team Size"))
    flws_managed = columns.Column(verbose_name=_("No. of FLWs Managed"))
    website = SpreadsheetSafeColumn(verbose_name=_("Website"))
    office_address = SpreadsheetSafeColumn(verbose_name=_("Office Address"))
    contact_emails = SpreadsheetSafeColumn(verbose_name=_("Email Addresses"))
    eoi_links = SpreadsheetSafeColumn(verbose_name=_("EOI Links"))
    latest_msa_link = SpreadsheetSafeColumn(verbose_name=_("Latest MSA Link"))
    latest_work_order_link = SpreadsheetSafeColumn(verbose_name=_("Latest Work Order Link"))
    notes = SpreadsheetSafeColumn(verbose_name=_("Organization Notes"))
    is_test = columns.BooleanColumn(verbose_name=_("Test Organization?"))

    def value_status(self, record):
        return record.get_status_display()

    def value_has_used_connect(self, value):
        return _("Yes") if value else _("No")

    def value_is_test(self, value):
        return _("Yes") if value else _("No")


class PrimarySectorTable(ManagedOptionTable):
    organization_count = columns.Column(verbose_name=_("Organizations"), attrs=STAT_COLUMN_ATTRS)

    class Meta(ManagedOptionTable.Meta):
        model = PrimarySector
