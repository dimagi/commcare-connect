from decimal import Decimal

import pytest

from commcare_connect.opportunity.models import CompletedWorkStatus
from commcare_connect.opportunity.tests.factories import PaymentInvoiceFactory, PaymentUnitFactory
from commcare_connect.opportunity.tests.invoice_helpers import (
    FEB,
    FEB_APPROVAL,
    FEB_END,
    JAN,
    JAN_APPROVAL,
    JAN_END,
    billed_invoice,
    completed_work,
)
from commcare_connect.opportunity.utils.invoice_line_items import (
    ServiceSummaryLine,
    get_billable_delivery_rows_for_export,
    get_billable_line_items,
    get_invoice_delivery_rows_for_export,
    get_invoice_line_items,
    get_invoice_service_summary,
    total_late_delta_units,
)


@pytest.mark.django_db
class TestInvoicedLineItems:
    def test_reads_frozen_rows_grouped_by_payment_unit_and_month(self, billing_setup):
        access, payment_unit = billing_setup
        other_unit = PaymentUnitFactory(opportunity=access.opportunity, amount=50, org_amount=0)
        completed_work(access, payment_unit)
        completed_work(access, payment_unit)
        completed_work(access, other_unit)
        invoice = billed_invoice(access.opportunity, JAN, FEB_END)

        items = get_invoice_line_items(invoice)

        by_name = {item.payment_unit_name: item for item in items}
        assert len(items) == 2
        assert total_late_delta_units(items) == 0  # every work here is a first billing
        assert by_name[payment_unit.name].number_approved == 2
        assert by_name[payment_unit.name].flw_pay.local == Decimal("200")
        assert by_name[payment_unit.name].org_pay.local == Decimal("40")
        assert by_name[payment_unit.name].total_pay.local == Decimal("240")
        assert by_name[payment_unit.name].total_pay.usd == Decimal("240")
        assert by_name[payment_unit.name].month == JAN
        assert by_name[payment_unit.name].payment_unit_id == payment_unit.payment_unit_id
        assert by_name[payment_unit.name].exchange_rate == Decimal("1")
        assert by_name[other_unit.name].flw_pay.local == Decimal("50")
        assert by_name[other_unit.name].org_pay.local == Decimal("0")
        assert by_name[other_unit.name].total_pay.local == Decimal("50")
        assert by_name[other_unit.name].total_pay.usd == Decimal("50")

    def test_a_later_approval_does_not_change_an_issued_invoice(self, billing_setup):
        """The drift acceptance case: recomputing saved_* after issue must not move the line items."""
        access, payment_unit = billing_setup
        work = completed_work(access, payment_unit)
        invoice = billed_invoice(access.opportunity, JAN, JAN_END)

        work.saved_approved_count = 5
        work.saved_payment_accrued = 500
        work.save(update_fields=["saved_approved_count", "saved_payment_accrued"])

        (item,) = get_invoice_line_items(invoice)
        assert item.number_approved == 1
        assert item.total_pay.local == Decimal("120")

    def test_no_rows_yields_no_items(self, billing_setup):
        access, _ = billing_setup
        invoice = PaymentInvoiceFactory(opportunity=access.opportunity, service_delivery=True, end_date=FEB_END)

        assert get_invoice_line_items(invoice) == []


@pytest.mark.django_db
class TestWorkPayRowReaders:
    def test_reads_the_frozen_delta_and_the_delivery_it_came_from(self, billing_setup):
        access, payment_unit = billing_setup
        work = completed_work(access, payment_unit, approved=3, invoiced=1)

        invoice = billed_invoice(access.opportunity)
        (row,) = get_invoice_delivery_rows_for_export(invoice)

        assert row.completed_work == work
        assert row.billed_count == 2  # the unbilled delta, not saved_approved_count
        assert row.month == FEB  # a late delta bills under the invoice's month
        assert row.is_delta is True
        assert row.flw_pay.local == Decimal("200")
        assert row.org_pay.local == Decimal("40")
        assert row.total_pay.local == Decimal("240")
        assert row.total_pay.usd == Decimal("240")
        assert row.exchange_rate.rate == Decimal("1")

    def test_issued_rows_stay_frozen_while_billable_rows_move_on(self, billing_setup):
        """Why there are two readers: an issued invoice's export shows what was billed, while the
        preview shows what is still owed."""
        access, payment_unit = billing_setup
        work = completed_work(access, payment_unit, status=CompletedWorkStatus.approved, approved=1, invoiced=0)
        invoice = billed_invoice(access.opportunity, JAN, JAN_END)

        work.saved_approved_count = 3
        work.save(update_fields=["saved_approved_count"])

        (frozen,) = get_invoice_delivery_rows_for_export(invoice)
        (billable,) = get_billable_delivery_rows_for_export(access.opportunity, FEB, FEB_END)

        assert frozen.billed_count == 1
        assert frozen.total_pay.local == Decimal("120")
        assert billable.billed_count == 2
        assert billable.total_pay.local == Decimal("240")

    def test_a_month_mixes_first_billings_and_deltas(self, billing_setup):
        access, payment_unit = billing_setup
        late = completed_work(access, payment_unit, approved_on=JAN_APPROVAL, approved=1, invoiced=0)
        billed_invoice(access.opportunity, JAN, JAN_END)
        late.saved_approved_count = 2
        late.save(update_fields=["saved_approved_count"])
        fresh = completed_work(access, payment_unit, approved_on=FEB_APPROVAL)

        (previewed,) = get_billable_line_items(access.opportunity, FEB, FEB_END)
        # total 2 new deliveries, 1 of which is a late delta
        assert previewed.number_approved == 2
        assert previewed.late_delta_units == 1

        february = billed_invoice(access.opportunity, FEB, FEB_END)

        rows = {row.completed_work: row for row in get_invoice_delivery_rows_for_export(february)}

        assert {row.month for row in rows.values()} == {FEB}
        assert rows[late].billed_count == 1
        assert rows[late].is_delta is True
        assert rows[fresh].billed_count == 1
        assert rows[fresh].is_delta is False

        (frozen,) = get_invoice_line_items(february)
        assert frozen.number_approved == 2
        assert frozen.late_delta_units == 1


@pytest.mark.django_db
class TestInvoiceServiceSummary:
    def test_flw_and_org_pay_lines(self, billing_setup):
        access, payment_unit = billing_setup
        completed_work(access, payment_unit, approved=2)
        invoice = billed_invoice(access.opportunity)

        summary = get_invoice_service_summary(invoice)

        assert len(summary) == 2
        assert summary[0].amount_local == Decimal("200")
        assert "2 verified visits x USD 100.00" in summary[0].label
        assert summary[1].amount_local == Decimal("40")
        assert "20% of delivered service value" in summary[1].label

    def test_one_row_per_payment_unit_plus_one_aggregated_org_fee_row(self, billing_setup):
        access, payment_unit = billing_setup
        other_unit = PaymentUnitFactory(opportunity=access.opportunity, amount=50, org_amount=10)
        completed_work(access, payment_unit, approved=2)
        completed_work(access, other_unit, approved=3)
        invoice = billed_invoice(access.opportunity)

        summary = get_invoice_service_summary(invoice)

        assert len(summary) == 3
        by_amount = {line.amount_local: line for line in summary}
        assert payment_unit.name in by_amount[Decimal("200")].label
        assert "2 verified visits x USD 100.00" in by_amount[Decimal("200")].label
        assert other_unit.name in by_amount[Decimal("150")].label
        assert "3 verified visits x USD 50.00" in by_amount[Decimal("150")].label
        # org pay is aggregated into a single row: 2*20 + 3*10 = 70
        assert "of delivered service value" in by_amount[Decimal("70")].label

    def test_omits_org_line_when_org_pay_is_zero(self, billing_setup):
        access, payment_unit = billing_setup
        payment_unit.org_amount = 0
        payment_unit.save(update_fields=["org_amount"])
        completed_work(access, payment_unit, approved=1)
        invoice = billed_invoice(access.opportunity)

        summary = get_invoice_service_summary(invoice)

        assert len(summary) == 1
        assert summary[0].amount_local == Decimal("100")

    def test_custom_invoice_uses_its_own_description_and_amount(self):
        invoice = PaymentInvoiceFactory(service_delivery=False, amount=Decimal("200.00"), description="Consulting")

        summary = get_invoice_service_summary(invoice)

        assert summary == [ServiceSummaryLine(label="Consulting", amount_local=Decimal("200.00"))]

    def test_service_delivery_invoice_without_billed_line_items_falls_back_to_its_amount(self):
        invoice = PaymentInvoiceFactory(service_delivery=True, amount=Decimal("150.50"))

        summary = get_invoice_service_summary(invoice)

        assert len(summary) == 1
        assert summary[0].amount_local == Decimal("150.50")
