from django.apps import apps
from django.core.management import BaseCommand
from django.db import transaction
from django.utils.timezone import now

from commcare_connect.utils.itertools import batched

BATCH_SIZE = 1000


# TODO: delete this command once it has been run after the pay rate history deploy (CCCT-3013) and no unit is
# left without a pay rate row. Migration 0161 keeps its own copy of the backfill, so nothing else depends on it.
class Command(BaseCommand):
    help = (
        "Adds a pay rate row for payment units that have none. The data migration does this on deploy; "
        "run it again for units created during the deploy, before the new code was serving."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run", action="store_true", help="Show how many rows would be created, without writing them."
        )

    def handle(self, *args, dry_run=False, **options):
        with transaction.atomic():
            created = _backfill_pay_rates(apps, dry_run=dry_run)
        if dry_run:
            self.stdout.write(f"Would create {created} pay rate rows.")
        else:
            self.stdout.write(f"Created {created} pay rate rows.")


def _backfill_pay_rates(apps, dry_run=False):
    """Give each payment unit without a pay rate row one row from its current pay.

    Safe to run again: units that already have a row are skipped. Returns the number of rows created, or that would
    be created with dry_run. Migration 0161 has its own copy; keep the two in step while both exist.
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
        # See migration 0161 for why the opportunity's start date stands in for the unit's creation date
        effective_from=min(unit.opportunity.start_date, today),
        # Hardcoded rather than const SYSTEM_USER, to match the rows the data migration writes
        created_by="system",
        modified_by="system",
    )
