from django.db import migrations
from django.utils.timezone import now

from commcare_connect.utils.itertools import batched

BATCH_SIZE = 1000


def backfill(apps, schema_editor):
    _backfill_pay_rates(apps)


def _backfill_pay_rates(apps):
    """Give each payment unit without a pay rate row one row from its current pay. Returns the number created.

    A copy of the backfill_pay_rates command's logic, so this migration never changes with app code.
    """
    PaymentUnit = apps.get_model("opportunity", "PaymentUnit")
    PaymentUnitRate = apps.get_model("opportunity", "PaymentUnitRate")

    today = now().date()
    units = PaymentUnit.objects.filter(pay_rates__isnull=True).select_related("opportunity").order_by("pk")
    rates = (_pay_rate_for(PaymentUnitRate, unit, today) for unit in units.iterator(chunk_size=BATCH_SIZE))
    created = 0
    for batch in batched(rates, BATCH_SIZE):
        created += len(PaymentUnitRate.objects.bulk_create(batch))
    return created


def _pay_rate_for(PaymentUnitRate, unit, today):
    return PaymentUnitRate(
        payment_unit=unit,
        flw_amount=unit.amount,
        org_amount=unit.org_amount,
        # A rate starts when its unit is created: workers can join before the unit starts, and budget checks need a
        # pay rate. The unit's start date can be later than its creation, so it isn't used. PaymentUnit stores no
        # created date, so the opportunity's start date stands in for it, or today if the opportunity hasn't started.
        effective_from=min(unit.opportunity.start_date, today),
        created_by="system",
        modified_by="system",
    )


class Migration(migrations.Migration):
    dependencies = [
        ("opportunity", "0160_paymentunitrate"),
    ]

    operations = [
        migrations.RunPython(backfill, migrations.RunPython.noop, hints={"run_on_secondary": False}),
    ]
