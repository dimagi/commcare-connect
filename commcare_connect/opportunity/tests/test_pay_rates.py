import importlib
from datetime import timedelta
from io import StringIO

import pytest
from django.apps import apps
from django.core.management import call_command
from django.utils.timezone import now

from commcare_connect.opportunity.management.commands import backfill_pay_rates as command
from commcare_connect.opportunity.models import SYSTEM_USER, PaymentUnit, PaymentUnitRate
from commcare_connect.opportunity.tests.factories import OpportunityFactory, PaymentUnitFactory


def _days_from_today(days):
    return now().date() + timedelta(days=days)


migration = importlib.import_module("commcare_connect.opportunity.migrations.0163_backfill_payment_unit_rates")
amount_events_migration = importlib.import_module(
    "commcare_connect.opportunity.migrations.0164_paymentunitrate_amount_events"
)


@pytest.fixture(params=[migration, command], ids=["migration", "command"])
def backfill_pay_rates(request):
    # The migration and the command each keep a copy of the backfill, so both are tested
    return request.param._backfill_pay_rates


@pytest.fixture
def run_backfill(backfill_pay_rates):
    def run():
        # Units get their Initial Pay Rate on creation, so remove the rows to act like units from before this feature
        PaymentUnitRate.objects.all().delete()
        return backfill_pay_rates(apps)

    return run


@pytest.mark.django_db
class TestBackfillPayRates:
    @pytest.mark.parametrize(
        "opp_start, unit_start, expected",
        [
            (-10, None, -10),  # opportunity started: its start date
            (-10, +5, -10),  # the unit's own start date doesn't decide it
            (0, None, 0),
            (+5, None, 0),  # opportunity not started yet: today
        ],
    )
    def test_effective_from(self, run_backfill, opp_start, unit_start, expected):
        unit = PaymentUnitFactory(
            opportunity=OpportunityFactory(start_date=_days_from_today(opp_start)),
            start_date=None if unit_start is None else _days_from_today(unit_start),
        )

        assert run_backfill() == 1

        rate = unit.pay_rates.get()
        assert rate.effective_from == _days_from_today(expected)
        assert rate.workers_notified_on is None
        assert rate.created_by == rate.modified_by == SYSTEM_USER

    def test_copies_amounts_including_zero(self, run_backfill):
        paid = PaymentUnitFactory(amount=4, org_amount=1)
        unpaid = PaymentUnitFactory(amount=0, org_amount=0)

        run_backfill()

        assert [(r.flw_amount, r.org_amount) for r in (paid.pay_rates.get(), unpaid.pay_rates.get())] == [
            (4, 1),
            (0, 0),
        ]

    def test_covers_ended_and_child_units(self, run_backfill):
        ended = PaymentUnitFactory(
            opportunity=OpportunityFactory(start_date=_days_from_today(-60), end_date=_days_from_today(-30))
        )
        parent = PaymentUnitFactory()
        child = PaymentUnitFactory(opportunity=parent.opportunity, parent_payment_unit=parent)

        assert run_backfill() == 3

        for unit in (ended, parent, child):
            assert unit.pay_rates.count() == 1

    def test_only_fills_units_without_a_row(self, backfill_pay_rates):
        kept = PaymentUnitFactory()
        missing = PaymentUnitFactory()
        kept_rate = kept.pay_rates.get()
        missing.pay_rates.all().delete()

        assert backfill_pay_rates(apps) == 1
        assert backfill_pay_rates(apps) == 0

        assert kept.pay_rates.get().pk == kept_rate.pk
        assert missing.pay_rates.count() == 1

    @pytest.mark.parametrize(
        "args, rows_after, message",
        [
            ([], 1, "Created 1 pay rate rows and synced 0 Active Pay Rates."),
            (["--dry-run"], 0, "Would create 1 pay rate rows and sync 0 Active Pay Rates."),
        ],
    )
    def test_command_fills_units_created_during_deploy(self, args, rows_after, message):
        unit = PaymentUnitFactory()
        unit.pay_rates.all().delete()
        out = StringIO()

        call_command("backfill_pay_rates", *args, stdout=out)

        assert unit.pay_rates.count() == rows_after
        assert message in out.getvalue()

    @pytest.mark.parametrize(
        "args, flw_amount_after, message",
        [
            ([], 8, "Created 0 pay rate rows and synced 1 Active Pay Rates."),
            (["--dry-run"], 4, "Would create 0 pay rate rows and sync 1 Active Pay Rates."),
        ],
    )
    def test_command_syncs_pay_rates_left_stale_by_edits_during_deploy(self, args, flw_amount_after, message):
        unit = PaymentUnitFactory(amount=4, org_amount=1)
        in_step = PaymentUnitFactory(amount=5)
        # Old code edits only the unit's fields
        PaymentUnit.objects.filter(pk=unit.pk).update(amount=8)
        out = StringIO()

        call_command("backfill_pay_rates", *args, stdout=out)

        rate = unit.pay_rates.get()
        assert (rate.flw_amount, rate.org_amount) == (flw_amount_after, 1)
        assert in_step.pay_rates.get().flw_amount == 5
        assert message in out.getvalue()


@pytest.mark.django_db
def test_existing_rates_get_a_starting_event_so_their_first_edit_shows_old_amounts():
    unit = PaymentUnitFactory(amount=4, org_amount=1)
    tracked = PaymentUnitFactory()
    # Act like a rate from before tracking started
    unit.pay_rates.get().amount_events.all().delete()

    amount_events_migration._record_existing_amounts(apps)

    assert tracked.pay_rates.get().amount_events.count() == 1
    unit.amount = 8
    unit.save()
    edits = unit.pay_rates.get().amount_edits()
    assert [(edit.old_flw_amount, edit.old_org_amount, edit.new_flw_amount) for edit in edits] == [(4, 1, 8)]
