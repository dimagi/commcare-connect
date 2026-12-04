"""Shared setup for the invoice billing tests: dates, completed work and billed invoices."""

from datetime import UTC, date, datetime

from commcare_connect.opportunity.models import CompletedWorkStatus
from commcare_connect.opportunity.tests.factories import (
    CompletedWorkFactory,
    CompletedWorkInvoiceFactory,
    PaymentInvoiceFactory,
)
from commcare_connect.opportunity.utils.invoice_line_items import (
    _build_billable_rows,
    bill_invoice,
    get_billable_completed_works_qs,
)
from commcare_connect.utils.datetime import get_month_start_date

JAN = date(2026, 1, 1)
JAN_END = date(2026, 1, 31)
FEB = date(2026, 2, 1)
FEB_END = date(2026, 2, 28)
MAR = date(2026, 3, 1)
MAR_END = date(2026, 3, 31)
JAN_APPROVAL = datetime(2026, 1, 15, tzinfo=UTC)
FEB_APPROVAL = datetime(2026, 2, 20, tzinfo=UTC)
APR_APPROVAL = datetime(2026, 4, 2, tzinfo=UTC)
APR_END = date(2026, 4, 30)


DEFAULT_WORK = {
    "approved": 1,
    "invoiced": 0,
    "approved_on": JAN_APPROVAL,
    "status": CompletedWorkStatus.approved,
}


def completed_work(access, payment_unit, **overrides):
    """A completed work. `overrides` may set any key of DEFAULT_WORK."""
    if unknown := overrides.keys() - DEFAULT_WORK.keys():
        raise TypeError(f"Unknown completed work fields: {sorted(unknown)}")
    fields = DEFAULT_WORK | overrides
    approved_on, invoiced = fields["approved_on"], fields["invoiced"]
    work = CompletedWorkFactory(
        opportunity_access=access,
        payment_unit=payment_unit,
        status=fields["status"],
        saved_approved_count=fields["approved"],
        invoiced_approved_count=invoiced,
        status_modified_date=approved_on,
    )
    if invoiced:
        CompletedWorkInvoiceFactory(
            invoice__opportunity=access.opportunity,
            completed_work=work,
            billed_count=invoiced,
            month=get_month_start_date(approved_on),
            is_delta=False,
        )
    return work


def service_delivery_invoice(opportunity, start_date=JAN, end_date=FEB_END):
    """An unsaved service delivery invoice. `bill_invoice` saves it, and only if there is a delta."""
    return PaymentInvoiceFactory.build(
        opportunity=opportunity,
        service_delivery=True,
        amount=0,
        amount_usd=0,
        start_date=start_date,
        end_date=end_date,
    )


def billed_invoice(opportunity, start_date=JAN, end_date=FEB_END):
    """A service delivery invoice with its line items already frozen."""
    invoice = service_delivery_invoice(opportunity, start_date, end_date)
    bill_invoice(invoice, start_date=start_date, end_date=end_date)
    return invoice


def billable_rows(opportunity, start_date, end_date):
    works = get_billable_completed_works_qs(opportunity, start_date, end_date)
    return _build_billable_rows(works, opportunity.currency_code, end_date)
