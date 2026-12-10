from datetime import UTC, date, datetime
from decimal import ROUND_HALF_EVEN, Decimal

import pytest
from dateutil.relativedelta import relativedelta

from commcare_connect.opportunity.models import CompletedWorkStatus
from commcare_connect.opportunity.tests.factories import (
    ExchangeRateFactory,
    OpportunityAccessFactory,
    PaymentUnitFactory,
)
from commcare_connect.opportunity.tests.invoice_helpers import (
    APR_APPROVAL,
    APR_END,
    FEB,
    FEB_END,
    JAN,
    JAN_APPROVAL,
    JAN_END,
    MAR,
    billable_rows,
    billed_invoice,
    completed_work,
)
from commcare_connect.opportunity.utils.invoice_line_items import (
    CENTS,
    get_billable_completed_works_qs,
    get_billable_line_items,
    group_line_items,
)
from commcare_connect.utils.datetime import get_month_start_date


@pytest.mark.django_db
class TestBillableSelection:
    @pytest.mark.parametrize(
        "work, window",
        [
            pytest.param({}, (JAN, JAN_END), id="first-billing-in-window"),
            # A late duplicate keeps status_modified_date at the original (January) approval, so the
            # window's start can't sensibly apply -- it must bill on the next invoice regardless.
            pytest.param({"approved": 2, "invoiced": 1}, (FEB, FEB_END), id="late-delta-bypasses-window-start"),
            pytest.param(
                {"approved": 2, "invoiced": 1, "approved_on": APR_APPROVAL},
                (FEB, APR_END),
                id="late-delta-inside-window-end",
            ),
        ],
    )
    def test_billable(self, billing_setup, work, window):
        work = completed_work(*billing_setup, **work)

        assert list(get_billable_completed_works_qs(work.opportunity_access.opportunity, *window)) == [work]

    @pytest.mark.parametrize(
        "work, window",
        [
            pytest.param({}, (FEB, FEB_END), id="first-billing-out-of-window"),
            # The window's end does apply: a back-dated invoice must not bill an approval that only
            # landed in April. It bills on the next window that ends after it.
            pytest.param(
                {"approved": 2, "invoiced": 1, "approved_on": APR_APPROVAL},
                (FEB, FEB_END),
                id="late-delta-after-window-end",
            ),
            pytest.param({"approved": 2, "invoiced": 2}, (JAN, FEB_END), id="fully-billed"),
            pytest.param({"status": CompletedWorkStatus.pending}, (JAN, FEB_END), id="not-approved"),
        ],
    )
    def test_not_billable(self, billing_setup, work, window):
        work = completed_work(*billing_setup, **work)

        assert not get_billable_completed_works_qs(work.opportunity_access.opportunity, *window).exists()


@pytest.mark.django_db
class TestBillableRows:
    def test_prices_only_the_unbilled_delta_including_org_pay(self, billing_setup):
        access, payment_unit = billing_setup
        completed_work(access, payment_unit, approved=3, invoiced=1)

        (row,) = billable_rows(access.opportunity, JAN, FEB_END)

        assert row.billed_count == 2
        assert row.flw_pay.local == Decimal("200")
        assert row.org_pay.local == Decimal("40")
        assert row.total_pay.local == Decimal("240")
        assert row.exchange_rate.rate == Decimal("1")
        assert row.total_pay.usd == Decimal("240")

    @pytest.mark.parametrize(
        "rate, flw_pay, org_pay",
        [
            pytest.param({"flw_amount": 150, "org_amount": 30}, "300", "60", id="follows-the-row"),
            pytest.param({"org_amount": 0}, "200", "0", id="no-org-pay"),
        ],
    )
    def test_prices_at_the_active_pay_rate(self, billing_setup, rate, flw_pay, org_pay):
        access, payment_unit = billing_setup
        payment_unit.pay_rates.update(**rate)
        completed_work(access, payment_unit, approved=2)

        (row,) = billable_rows(access.opportunity, JAN, FEB_END)
        invoice = billed_invoice(access.opportunity)

        assert (row.flw_pay.local, row.org_pay.local) == (Decimal(flw_pay), Decimal(org_pay))
        assert invoice.amount == Decimal(flw_pay) + Decimal(org_pay)

    @pytest.mark.parametrize(
        "work, end_date_to_month",
        [
            pytest.param({}, (FEB_END, JAN), id="first-billing-takes-its-approval-month"),
            # A late delta's status_modified_date is frozen at the January approval, so it can only
            # be billed under the month the invoice covers.
            pytest.param({"approved": 2, "invoiced": 1}, (FEB_END, FEB), id="late-delta-takes-the-billing-month"),
            # An NM types the window by hand, so the end date need not be a month end. The delta
            # takes the month it falls in, truncated to the 1st.
            pytest.param(
                {"approved": 2, "invoiced": 1},
                (date(2026, 3, 15), MAR),
                id="late-delta-takes-a-mid-month-end-date",
            ),
        ],
    )
    def test_attributes_the_delta_to_a_month(self, billing_setup, work, end_date_to_month):
        access, payment_unit = billing_setup
        end_date, expected_month = end_date_to_month
        completed_work(access, payment_unit, approved_on=JAN_APPROVAL, **work)

        (row,) = billable_rows(access.opportunity, JAN, end_date)

        assert row.month == expected_month

    @pytest.mark.parametrize("start_date, end_date", [(JAN, None), (None, FEB_END), (None, None)])
    def test_both_window_bounds_are_required(self, billing_setup, start_date, end_date):
        access, _ = billing_setup

        with pytest.raises(ValueError):
            billable_rows(access.opportunity, start_date, end_date)


@pytest.mark.django_db
class TestLineItemGrouping:
    def test_groups_by_payment_unit_and_month_in_month_order(self, billing_setup):
        access, payment_unit = billing_setup
        other_unit = PaymentUnitFactory(opportunity=access.opportunity, amount=50, org_amount=0)
        completed_work(access, payment_unit)
        completed_work(access, payment_unit)
        completed_work(access, other_unit)
        completed_work(access, payment_unit, approved=2, invoiced=1)  # late delta -> February

        items = group_line_items(billable_rows(access.opportunity, JAN, FEB_END))

        assert [item.month for item in items] == [JAN, JAN, FEB]
        by_key = {(item.month, item.payment_unit_name): item for item in items}
        assert len(by_key) == 3
        # 2 works for Jan and first payment unit
        january = by_key[(JAN, payment_unit.name)]
        assert january.number_approved == 2
        assert january.flw_pay.local == Decimal("200")
        assert january.org_pay.local == Decimal("40")
        assert january.total_pay.local == Decimal("240")
        assert january.exchange_rate == Decimal("1")
        # 1 work for Jan and other payment unit
        assert by_key[(JAN, other_unit.name)].total_pay.local == Decimal("50")
        # 1 delta for first payment unit, covered in february
        assert by_key[(FEB, payment_unit.name)].number_approved == 1

    def test_same_named_payment_units_stay_separate_line_items(self, billing_setup):
        """Grouping is by payment unit id: `name` is not unique within an opportunity, and merging
        two units into one line item would understate the row count and hide one unit's rate."""
        access, payment_unit = billing_setup
        twin = PaymentUnitFactory(opportunity=access.opportunity, name=payment_unit.name, amount=7, org_amount=0)
        completed_work(access, payment_unit)
        completed_work(access, twin)

        items = group_line_items(billable_rows(access.opportunity, JAN, JAN_END))

        assert [item.payment_unit_name for item in items] == [payment_unit.name, payment_unit.name]
        assert sorted(item.total_pay.local for item in items) == [Decimal("7"), Decimal("120")]


@pytest.mark.django_db
class TestBillableLineItemsAcrossMonths:
    @pytest.fixture
    def access(self):
        """A USD opportunity with a baseline rate of 1; each test adds its own payment units."""
        opp_access = OpportunityAccessFactory()
        ExchangeRateFactory(
            currency_code=opp_access.opportunity.currency_code, rate=Decimal("1"), rate_date=date(2020, 1, 1)
        )
        return opp_access

    def test_groups_each_month_and_unit_at_the_rate_in_force(self, access):
        two_months_ago, one_month_ago, now = self._recent_months()
        rates = self._pin_monthly_rates(
            access.opportunity, [(two_months_ago, "0.25"), (one_month_ago, "0.50"), (now, "0.75")]
        )
        unit_a = PaymentUnitFactory(opportunity=access.opportunity, amount=100, org_amount=0)
        unit_b = PaymentUnitFactory(opportunity=access.opportunity, amount=50, org_amount=0)
        # One entry per expected line item; the list is each of its works' saved_approved_count.
        groups = [
            (two_months_ago, unit_a, [1, 1]),
            (two_months_ago, unit_b, [1]),
            (one_month_ago, unit_a, [2]),
            (now, unit_a, [1]),
            (now, unit_b, [1]),
        ]
        for approved_on, payment_unit, approvals in groups:
            for approved in approvals:
                completed_work(access, payment_unit, approved=approved, approved_on=approved_on)

        items = self._billable_items(access.opportunity)

        assert len(items) == len(groups)
        by_key = {(item.month.month, item.payment_unit_name): item for item in items}
        for approved_on, payment_unit, approvals in groups:
            item = by_key[(approved_on.month, payment_unit.name)]
            self._assert_priced(item, sum(approvals), payment_unit, rates[approved_on.month])

    def test_total_includes_org_pay(self, access):
        payment_unit = PaymentUnitFactory(opportunity=access.opportunity, amount=10, org_amount=4)
        now = datetime.now(tz=UTC)
        self._pin_monthly_rates(access.opportunity, [(now, "2")])
        completed_work(access, payment_unit, approved=2, approved_on=now)

        (item,) = self._billable_items(access.opportunity)
        # Raw FLW/Org breakdowns are surfaced separately.
        assert item.flw_pay.local == Decimal("20")
        assert item.org_pay.local == Decimal("8")
        assert item.flw_pay.usd == Decimal("10")
        assert item.org_pay.usd == Decimal("4")
        # Totals always fold in org pay (FLW + Org).
        assert item.total_pay.local == Decimal("28")
        assert item.total_pay.usd == Decimal("14")

    def _billable_items(self, opportunity):
        """These tests span three months back, so bill from before the earliest through today."""
        start_date = (datetime.now(tz=UTC) - relativedelta(months=4)).date()
        return get_billable_line_items(opportunity, start_date, datetime.now(tz=UTC).date())

    def _recent_months(self):
        now = datetime.now(tz=UTC)
        return now - relativedelta(months=2), now - relativedelta(months=1), now

    def _pin_monthly_rates(self, opportunity, rates):
        return {
            approved_on.month: ExchangeRateFactory(
                currency_code=opportunity.currency_code,
                rate=Decimal(rate),
                rate_date=get_month_start_date(approved_on),
            ).rate
            for approved_on, rate in rates
        }

    @staticmethod
    def _assert_priced(item, expected_count, payment_unit, expected_rate):
        total_local = expected_count * payment_unit.amount

        assert item.number_approved == expected_count
        assert item.total_pay.local == total_local
        assert item.exchange_rate == expected_rate
        assert item.total_pay.usd == (total_local / expected_rate).quantize(CENTS, rounding=ROUND_HALF_EVEN)
