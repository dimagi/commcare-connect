import calendar
import datetime
import secrets
from urllib.parse import urlencode

from allauth.utils import build_absolute_uri
from django.db.models import Count, Min, Q
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from commcare_connect.opportunity.models import InvoiceStatus
from commcare_connect.opportunity.utils.invoice_line_items import billable_works_qs
from commcare_connect.utils.datetime import (
    get_end_date_previous_month,
    get_month_series,
    get_month_start_date,
    parse_year_month,
)

# Months shown as chips on the invoice list; older ones go into the dropdown.
RECENT_MONTH_COUNT = 6


def get_start_date_for_invoice(opportunity):
    """Return the invoice window start.

    Use the earliest unbilled approval for works awaiting first billing.
    If only late deltas are billable, use the previous month as the start date.
    """
    aggregates = billable_works_qs(opportunity).aggregate(
        first_billing_date=Min("status_modified_date", filter=Q(has_first_billing=False)),
        late_delta_count=Count("id", filter=Q(has_first_billing=True)),
    )

    if aggregates["first_billing_date"]:
        start_date = aggregates["first_billing_date"]
    elif aggregates["late_delta_count"]:
        # No first billing pending: only late deltas remain, and a late delta bills under the month
        # being invoiced — the *previous* month, since that is the window the automated invoicing process uses.
        start_date = get_end_date_previous_month()
    else:
        # Nothing billable at all, preserves existing logic
        start_date = opportunity.start_date

    return get_month_start_date(start_date)


def get_end_date_for_invoice(start_date):
    last_day_previous_month = datetime.date.today().replace(day=1) - datetime.timedelta(days=1)

    if start_date > last_day_previous_month:
        return datetime.date.today() - datetime.timedelta(days=1)
    return last_day_previous_month


def filter_invoices_by_month(queryset, month_start):
    """Invoices that belong to the calendar month starting on `month_start`.

    A service delivery invoice belongs to every month its billing period overlaps, so an invoice
    spanning several months is listed under each of them. A custom invoice belongs to the month
    of its expense date. When those dates are missing the generation date decides.
    """
    month_end = month_start.replace(day=calendar.monthrange(month_start.year, month_start.month)[1])
    month = (month_start, month_end)

    period_overlaps = Q(
        service_delivery=True,
        start_date__isnull=False,
        end_date__isnull=False,
        start_date__lte=month_end,
        end_date__gte=month_start,
    )
    period_missing = Q(service_delivery=True) & (Q(start_date__isnull=True) | Q(end_date__isnull=True))
    expense_in_month = Q(service_delivery=False, date_of_expense__range=month)
    expense_missing = Q(service_delivery=False, date_of_expense__isnull=True)
    generated_in_month = Q(date__range=month)

    return queryset.filter(
        period_overlaps | expense_in_month | ((period_missing | expense_missing) & generated_in_month)
    )


def get_invoice_month_options(queryset):
    """The months that list at least one invoice in `queryset`, newest first.

    A billing period may run into the future; those months are not offered.
    """
    current_month = get_month_start_date(datetime.date.today())
    months = set()
    rows = queryset.values("service_delivery", "start_date", "end_date", "date_of_expense", "date")
    for row in rows:
        months.update(month for month in _invoice_months(row) if month <= current_month)
    return sorted(months, reverse=True)


def _invoice_months(row):
    """Python mirror of the `filter_invoices_by_month` rule, for one invoice's date fields."""
    if row["service_delivery"] and row["start_date"] and row["end_date"]:
        return get_month_series(get_month_start_date(row["start_date"]), get_month_start_date(row["end_date"]))
    if not row["service_delivery"] and row["date_of_expense"]:
        return [get_month_start_date(row["date_of_expense"])]
    return [get_month_start_date(row["date"])]


def split_month_options(month_options, selected_month=None, recent_count=RECENT_MONTH_COUNT):
    """Split the months into the chips shown inline and the ones behind the dropdown.

    The selected month is always a chip, however old it is, so the current filter stays visible.
    """
    chips = month_options[:recent_count]
    if selected_month and selected_month in month_options and selected_month not in chips:
        chips = chips + [selected_month]
    older = [month for month in month_options if month not in chips]
    return chips, older


def resolve_invoice_month(month_param, month_options, highlight=None):
    """Which month the invoice list shows: the requested one, everything for `all` or a highlight
    link, otherwise the most recent month. None means all months."""
    if month_param == "all" or highlight:
        return None
    requested = parse_year_month(month_param)
    if requested and requested <= get_month_start_date(datetime.date.today()):
        return requested
    return month_options[0] if month_options else None


def invoice_month_param(selected_month):
    """The `month` query value that reopens the invoice list on `selected_month` (None means all months)."""
    return selected_month.strftime("%Y-%m") if selected_month else "all"


def with_invoice_month(url, month_param):
    """Append the invoice list's `month` so pages reached from the list can return to the same month."""
    return f"{url}?{urlencode({'month': month_param})}" if month_param else url


def invoice_review_url(org_slug, invoice):
    """Absolute link to the invoice's review page, opened as a member of `org_slug`. Used in emails."""
    return build_absolute_uri(
        None,
        reverse(
            "opportunity:invoice_review",
            kwargs={
                "org_slug": org_slug,
                "opp_id": invoice.opportunity.opportunity_id,
                "pk": invoice.payment_invoice_id,
            },
        ),
    )


def generate_invoice_number():
    return secrets.token_hex(5).upper()


class InvoiceWorkflow:
    """Domain workflow rules for invoice status transitions."""

    ALLOWED_STATUS_TRANSITIONS = {
        InvoiceStatus.PENDING_NM_REVIEW: {
            InvoiceStatus.PENDING_PM_REVIEW,
            InvoiceStatus.CANCELLED_BY_NM,
        },
        InvoiceStatus.PENDING_PM_REVIEW: {
            InvoiceStatus.READY_TO_PAY,
            InvoiceStatus.REJECTED_BY_PM,
        },
        InvoiceStatus.READY_TO_PAY: {
            InvoiceStatus.REJECTED_BY_PM,
        },
    }

    ROLE_ALLOWED_STATUSES = {
        "network_manager": {
            InvoiceStatus.PENDING_PM_REVIEW,
            InvoiceStatus.CANCELLED_BY_NM,
        },
        "program_manager": {
            InvoiceStatus.READY_TO_PAY,
            InvoiceStatus.REJECTED_BY_PM,
        },
    }

    STATUS_UPDATE_MESSAGES = {
        InvoiceStatus.PENDING_PM_REVIEW: gettext_lazy("Invoice %(invoice_number)s has been submitted for approval."),
        InvoiceStatus.CANCELLED_BY_NM: gettext_lazy(
            "Invoice %(invoice_number)s has been cancelled by Network Manager."
        ),
        InvoiceStatus.READY_TO_PAY: gettext_lazy("Invoice %(invoice_number)s has been approved and is ready to pay."),
        InvoiceStatus.REJECTED_BY_PM: gettext_lazy("Invoice %(invoice_number)s has been rejected by Program Manager."),
    }

    @classmethod
    def validate_transition(cls, current_status, new_status, role):
        if not cls.is_transition_allowed(current_status, new_status):
            return False, _(
                "Invalid status transition. Current status: '%(current)s'. Cannot change to: '%(new)s'."
            ) % {"current": InvoiceStatus.get_label(current_status), "new": InvoiceStatus.get_label(new_status)}
        if not cls.can_role_perform_action(role, new_status):
            return False, _("You do not have permission to perform this action.")
        return True, None

    @classmethod
    def is_transition_allowed(cls, current_status, new_status):
        allowed_statuses = cls.ALLOWED_STATUS_TRANSITIONS.get(current_status, set())
        return new_status in allowed_statuses

    @classmethod
    def can_role_perform_action(cls, role, new_status):
        allowed_for_role = cls.ROLE_ALLOWED_STATUSES.get(role, set())
        return new_status in allowed_for_role

    @classmethod
    def get_status_update_message(cls, new_status, invoice_number):
        return cls.STATUS_UPDATE_MESSAGES.get(new_status, _("Invoice %(invoice_number)s status has been updated.")) % {
            "invoice_number": invoice_number
        }
