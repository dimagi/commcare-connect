from datetime import date
from decimal import Decimal

import pytest
from django.db.models import Sum

from commcare_connect.opportunity.models import CompletedWorkInvoice, Currency, PaymentInvoice
from commcare_connect.opportunity.tests.factories import ExchangeRateFactory, PaymentInvoiceFactory, PaymentUnitFactory
from commcare_connect.opportunity.tests.invoice_helpers import (
    APR_APPROVAL,
    FEB,
    FEB_APPROVAL,
    FEB_END,
    JAN,
    JAN_APPROVAL,
    JAN_END,
    MAR,
    MAR_END,
    billed_invoice,
    completed_work,
    service_delivery_invoice,
)
from commcare_connect.opportunity.utils.invoice import get_start_date_for_invoice
from commcare_connect.opportunity.utils.invoice_line_items import (
    bill_invoice,
    get_billable_completed_works_qs,
    get_invoice_line_items,
    rollback_invoice_line_items,
    total_late_delta_units,
)
from commcare_connect.utils.datetime import get_end_date_previous_month, get_month_start_date


@pytest.mark.django_db
class TestCreateInvoiceLineItems:
    @pytest.mark.parametrize(
        "approved, invoiced, expected_month, expected_delta",
        [
            pytest.param(2, 0, JAN, False, id="first-billing"),
            pytest.param(3, 1, FEB, True, id="late-delta"),
        ],
    )
    def test_snapshots_the_delta_and_advances_the_invoiced_count(
        self, billing_setup, approved, invoiced, expected_month, expected_delta
    ):
        access, payment_unit = billing_setup
        work = completed_work(access, payment_unit, approved=approved, invoiced=invoiced)
        invoice = billed_invoice(access.opportunity)

        row = CompletedWorkInvoice.objects.get(invoice=invoice, completed_work=work)
        assert row.billed_count == 2  # both cases have two unbilled units
        assert row.month == expected_month
        assert row.is_delta is expected_delta
        assert row.flw_amount_local == Decimal("200")
        assert row.flw_amount_usd == Decimal("200")
        assert row.org_amount_local == Decimal("40")
        assert row.org_amount_usd == Decimal("40")
        assert row.exchange_rate.rate == Decimal("1")
        work.refresh_from_db()
        assert work.invoiced_approved_count == approved

    @pytest.mark.parametrize(
        "currency_code, rate, work_count, expected_local, expected_usd",
        [
            pytest.param("USD", Decimal("1"), 2, Decimal("240"), Decimal("240"), id="usd"),
            # Each work is 100/3.6725 -> 27.23 plus 20/3.6725 -> 5.45, so 32.68 x 3. Without
            # per-work rounding this invoice would total 98.03 and stop matching its line items.
            pytest.param("KES", Decimal("3.6725"), 3, Decimal("360"), Decimal("98.04"), id="kes-rounds-per-work"),
        ],
    )
    def test_invoice_totals_equal_the_sum_of_the_frozen_rows(
        self, billing_setup, currency_code, rate, work_count, expected_local, expected_usd
    ):
        """USD amounts are rounded per work before summing, so an invoice total can never drift from
        the line items stored against it."""
        access, payment_unit = billing_setup
        if currency_code != "USD":
            access.opportunity.currency = Currency.objects.get(code=currency_code)
            access.opportunity.save(update_fields=["currency"])
            ExchangeRateFactory(currency_code=currency_code, rate=rate, rate_date=date(2020, 1, 1))
        for _ in range(work_count):
            completed_work(access, payment_unit)
        invoice = billed_invoice(access.opportunity)

        invoice.refresh_from_db()
        assert invoice.amount == expected_local  # local amounts never round
        assert invoice.amount_usd == expected_usd
        assert invoice.work_items.count() == work_count
        stored = invoice.work_items.aggregate(
            local=Sum("flw_amount_local") + Sum("org_amount_local"),
            usd=Sum("flw_amount_usd") + Sum("org_amount_usd"),
        )
        assert invoice.amount == stored["local"]
        assert invoice.amount_usd == stored["usd"]

    def test_invoice_total_above_ten_to_the_eighth_in_local_currency_saves(self, billing_setup):
        """Low-value currencies (UGX) easily reach nine-digit invoice totals for an ordinary month."""
        access, _ = billing_setup
        currency, _ = Currency.objects.get_or_create(code="UGX", defaults={"name": "Ugandan Shilling"})
        access.opportunity.currency = currency
        access.opportunity.save(update_fields=["currency"])
        ExchangeRateFactory(currency_code="UGX", rate=Decimal("3780"), rate_date=date(2020, 1, 1))
        payment_unit = PaymentUnitFactory(opportunity=access.opportunity, amount=66690, org_amount=74100)
        work = completed_work(access, payment_unit, approved=1000)
        invoice = billed_invoice(access.opportunity)

        invoice.refresh_from_db()
        assert invoice.amount == Decimal("140790000")
        row = CompletedWorkInvoice.objects.get(invoice=invoice, completed_work=work)
        assert row.flw_amount_local == Decimal("66690000")
        assert row.org_amount_local == Decimal("74100000")
        assert invoice.amount_usd == row.flw_amount_usd + row.org_amount_usd

    def test_leaves_the_billing_window_alone(self, billing_setup):
        """The window is the caller's input — an NM types it — so nothing here may narrow it to the
        months that happened to be billable."""
        access, payment_unit = billing_setup
        completed_work(access, payment_unit, approved_on=FEB_APPROVAL)
        invoice = billed_invoice(access.opportunity, JAN, FEB_END)

        invoice.refresh_from_db()
        assert invoice.start_date == JAN
        assert invoice.end_date == FEB_END
        assert CompletedWorkInvoice.objects.get(invoice=invoice).month == FEB

    def test_nothing_billable_writes_no_invoice_at_all(self, billing_setup):
        access, payment_unit = billing_setup
        completed_work(access, payment_unit, approved=1, invoiced=1)  # fully billed
        invoice = service_delivery_invoice(access.opportunity)
        # Only what the earlier billing left behind; this call must add nothing to either table.
        before = (PaymentInvoice.objects.count(), CompletedWorkInvoice.objects.count())

        assert bill_invoice(invoice, start_date=JAN, end_date=FEB_END) == []

        assert invoice.pk is None
        assert (PaymentInvoice.objects.count(), CompletedWorkInvoice.objects.count()) == before

    @pytest.mark.parametrize(
        "second_window, expected_month",
        [
            pytest.param((FEB, FEB_END), FEB, id="on-the-next-invoice"),
            # February passes with no invoice at all: the delta must not be lost, so March picks
            # it up and bills it under March.
            pytest.param((MAR, MAR_END), MAR, id="after-a-skipped-month"),
        ],
    )
    def test_a_later_invoice_bills_only_the_new_delta(self, billing_setup, second_window, expected_month):
        """The forward-delta acceptance case: a late approval bills on the next invoice issued,
        attributed to that invoice's month, and leaves the first invoice untouched."""
        access, payment_unit = billing_setup
        work = completed_work(access, payment_unit)
        january = billed_invoice(access.opportunity, JAN, JAN_END)

        work.saved_approved_count = 2
        work.save(update_fields=["saved_approved_count"])

        start_date, end_date = second_window
        later = billed_invoice(access.opportunity, start_date, end_date)

        january.refresh_from_db()
        later.refresh_from_db()
        assert january.amount == Decimal("120")
        assert january.work_items.get().month == JAN  # the first invoice is untouched
        assert later.amount == Decimal("120")
        row = later.work_items.get()
        assert row.billed_count == 1
        assert row.month == expected_month
        work.refresh_from_db()
        assert work.invoiced_approved_count == 2


@pytest.mark.django_db
class TestRollbackInvoiceLineItems:
    def test_deletes_the_rows_and_reopens_the_work(self, billing_setup):
        access, payment_unit = billing_setup
        work = completed_work(access, payment_unit, approved=2)
        invoice = billed_invoice(access.opportunity)

        rollback_invoice_line_items(invoice)

        work.refresh_from_db()
        assert work.invoiced_approved_count == 0
        assert not invoice.work_items.exists()
        assert list(get_billable_completed_works_qs(access.opportunity, JAN, FEB_END)) == [work]

    def test_cancelling_one_of_two_covering_invoices_rolls_back_only_its_portion(self, billing_setup):
        access, payment_unit = billing_setup
        work = completed_work(access, payment_unit)
        january = billed_invoice(access.opportunity, JAN, JAN_END)
        work.saved_approved_count = 3
        work.save(update_fields=["saved_approved_count"])
        february = billed_invoice(access.opportunity, FEB, FEB_END)

        rollback_invoice_line_items(february)

        work.refresh_from_db()
        assert work.invoiced_approved_count == 1  # January's billing survives
        assert january.work_items.count() == 1
        assert not february.work_items.exists()

    def test_rollback_is_a_no_op_for_an_invoice_with_no_rows(self, billing_setup):
        access, _ = billing_setup
        invoice = PaymentInvoiceFactory(opportunity=access.opportunity, service_delivery=True, end_date=FEB_END)

        rollback_invoice_line_items(invoice)  # must not raise

        assert not invoice.work_items.exists()


@pytest.mark.django_db
class TestCancelledFirstBilling:
    @pytest.fixture
    def cancelled_first_billing(self, billing_setup):
        """January first-bills one unit, February bills a late duplicate,
        then January is cancelled. One unit is billable again and `invoiced` sits at 1, not 0."""
        access, payment_unit = billing_setup
        work = completed_work(access, payment_unit, approved=1, approved_on=JAN_APPROVAL)
        january = billed_invoice(access.opportunity, JAN, JAN_END)
        work.saved_approved_count = 2
        work.save(update_fields=["saved_approved_count"])
        february = billed_invoice(access.opportunity, FEB, FEB_END)

        rollback_invoice_line_items(january)

        work.refresh_from_db()
        assert work.invoiced_approved_count == 1  # February's billing still counts
        assert [row.is_delta for row in february.work_items.all()] == [True]
        return access, work

    @pytest.mark.parametrize(
        "window, billable",
        [
            # Re-issuing the cancelled period picks the unit back up...
            pytest.param((JAN, JAN_END), True, id="reissued-same-period"),
            # ...but a window that does not cover January defers it, the same as any work still
            # awaiting a first billing. Automated invoicing self-heals this via its start date.
            pytest.param((MAR, MAR_END), False, id="later-custom-window-defers-it"),
        ],
    )
    def test_selection_windows_the_work_again(self, cancelled_first_billing, window, billable):
        access, work = cancelled_first_billing

        qs = get_billable_completed_works_qs(access.opportunity, *window)

        assert list(qs) == ([work] if billable else [])

    def test_rebilling_attributes_it_to_its_approval_month(self, cancelled_first_billing):
        access, _ = cancelled_first_billing
        reissued = billed_invoice(access.opportunity, JAN, MAR_END)

        row = reissued.work_items.get()
        assert row.billed_count == 1
        assert row.month == JAN  # its approval month
        assert row.is_delta is False
        # Cancelling January released the unit's first billing, so re-billing it is a first billing
        # again and not a late delta. The displayed count has to follow that, not the earlier invoice.
        assert total_late_delta_units(get_invoice_line_items(reissued)) == 0

    def test_start_date_reaches_back_to_the_approval_month(self, cancelled_first_billing):
        access, _ = cancelled_first_billing

        assert get_start_date_for_invoice(access.opportunity) == JAN


@pytest.mark.django_db
class TestStartDateForInvoice:
    @pytest.mark.parametrize(
        "works, opportunity_start, expected",
        [
            pytest.param(
                [(1, 0, FEB_APPROVAL), (1, 0, APR_APPROVAL)],
                None,
                FEB,
                id="earliest-first-billing-approval-month",
            ),
            # A late delta's status_modified_date is frozen at the original (already billed)
            # approval, so it must not drag the start date back to January.
            pytest.param(
                [(2, 1, JAN_APPROVAL), (1, 0, APR_APPROVAL)],
                None,
                date(2026, 4, 1),
                id="late-delta-does-not-drag-it-back",
            ),
            # No invoice can come of this window at all, so today's behaviour is kept.
            pytest.param(
                [(1, 1, JAN_APPROVAL)],
                date(2025, 9, 14),
                date(2025, 9, 1),
                id="nothing-billable-falls-back-to-the-opportunity-start",
            ),
        ],
    )
    def test_start_date(self, billing_setup, works, opportunity_start, expected):
        access, payment_unit = billing_setup
        if opportunity_start:
            access.opportunity.start_date = opportunity_start
            access.opportunity.save(update_fields=["start_date"])
        for approved, invoiced, approved_on in works:
            completed_work(access, payment_unit, approved=approved, invoiced=invoiced, approved_on=approved_on)

        assert get_start_date_for_invoice(access.opportunity) == expected

    def test_falls_back_to_the_billing_month_when_only_late_deltas_remain(self, billing_setup):
        """Nothing awaits first billing, so anything still billable is a late delta — and a late
        delta bills under the invoice's own month."""
        access, payment_unit = billing_setup
        access.opportunity.start_date = date(2025, 9, 14)
        access.opportunity.save(update_fields=["start_date"])
        completed_work(access, payment_unit, approved=2, invoiced=1, approved_on=JAN_APPROVAL)

        start_date = get_start_date_for_invoice(access.opportunity)

        # Asserted as relationships so the test doesn't hardcode "now".
        end_date = get_end_date_previous_month()
        # For only late delta, it is start of billing month which defaults to last month.
        assert start_date <= end_date
        assert start_date == get_month_start_date(end_date)
