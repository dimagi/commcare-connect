from django.apps import apps
from django.core.management import BaseCommand
from django.db import transaction
from django.utils.timezone import now

from commcare_connect.opportunity.models import PaymentUnit
from commcare_connect.utils.itertools import batched

BATCH_SIZE = 1000


# TODO: delete this command once it has been run after the pay rate history deploy (CCCT-3013) and no unit is
# left without a pay rate row or with a stale one. The backfill payment unit rates migration keeps its own copy of
# the logic, so nothing else depends on it.
class Command(BaseCommand):
    help = (
        "Adds a pay rate row for payment units that have none, and syncs Active Pay Rates whose amounts differ "
        "from their unit's. The data migration adds the rows on deploy; run this afterwards for units created or "
        "edited during the deploy, before the new code was serving."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run", action="store_true", help="Show how many rows would be created or synced, without writing."
        )

    def handle(self, *args, dry_run=False, **options):
        with transaction.atomic():
            created = _backfill_pay_rates(apps, dry_run=dry_run)
            synced = _sync_stale_pay_rates(dry_run=dry_run)
        if dry_run:
            self.stdout.write(f"Would create {created} pay rate rows and sync {synced} Active Pay Rates.")
        else:
            self.stdout.write(f"Created {created} pay rate rows and synced {synced} Active Pay Rates.")


def _backfill_pay_rates(apps, dry_run=False):
    """Give each payment unit without a pay rate row one row from its current pay.

    Safe to run again: units that already have a row are skipped. Returns the number of rows created, or that would
    be created with dry_run. The backfill payment unit rates migration has its own copy; keep the two in step while
    both exist.
    """
    PaymentUnit = apps.get_model("opportunity", "PaymentUnit")
    PaymentUnitRate = apps.get_model("opportunity", "PaymentUnitRate")

    today = now().date()
    units = PaymentUnit.objects.filter(pay_rates__isnull=True).select_related("opportunity").order_by("pk")
    rates = (_pay_rate_for(PaymentUnitRate, unit, today) for unit in units.iterator(chunk_size=BATCH_SIZE))
    created = 0
    for batch in batched(rates, BATCH_SIZE):
        created += len(batch) if dry_run else len(PaymentUnitRate.objects.bulk_create(batch))
    return created


def _pay_rate_for(PaymentUnitRate, unit, today):
    return PaymentUnitRate(
        payment_unit=unit,
        flw_amount=unit.amount,
        org_amount=unit.org_amount,
        # See the backfill payment unit rates migration for why the opportunity's start date stands in for the unit's
        # creation date
        effective_from=min(unit.opportunity.start_date, today),
        # Hardcoded rather than const SYSTEM_USER, to match the rows the data migration writes
        created_by="system",
        modified_by="system",
    )


def _sync_stale_pay_rates(dry_run=False):
    """Copy each unit's amount/org_amount to its Active Pay Rate where they differ.

    Old code still serving during the deploy can edit a unit's pay after the backfill payment unit rates migration
    copied it to the rate. Until CCCT-3018 PMs edit the unit's fields, so those win. Returns the number of rates
    synced, or that would be.
    """
    synced = 0
    for unit in PaymentUnit.objects.prefetch_related("pay_rates").order_by("pk").iterator(chunk_size=BATCH_SIZE):
        rate = unit.current_pay_rate
        if rate and (rate.flw_amount, rate.org_amount) != (unit.amount, unit.org_amount):
            synced += 1
            if not dry_run:
                # Saving a unit copies its pay to its Active Pay Rate
                unit.save()
    return synced
