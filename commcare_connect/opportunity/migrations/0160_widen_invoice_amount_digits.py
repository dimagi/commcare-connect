import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):
    """Widen the invoice and payment amounts so low-value currencies (e.g. UGX) can hold monthly totals of
    10^8 or more.

    Increasing numeric precision (same scale) does not rewrite the table on PostgreSQL 9.2+, and none of
    these columns are indexed, but each ALTER still takes a brief ACCESS EXCLUSIVE lock on its table."""

    dependencies = [
        ("opportunity", "0159_learnmodule_time_estimate_minutes"),
    ]

    operations = [
        migrations.AlterField(
            model_name="paymentinvoice",
            name="amount",
            field=models.DecimalField(
                decimal_places=2, max_digits=15, validators=[django.core.validators.MinValueValidator(0)]
            ),
        ),
        migrations.AlterField(
            model_name="paymentinvoice",
            name="amount_usd",
            field=models.DecimalField(decimal_places=2, max_digits=15, null=True),
        ),
        migrations.AlterField(
            model_name="payment",
            name="amount",
            field=models.DecimalField(
                decimal_places=2, max_digits=15, validators=[django.core.validators.MinValueValidator(0)]
            ),
        ),
        migrations.AlterField(
            model_name="payment",
            name="amount_usd",
            field=models.DecimalField(decimal_places=2, max_digits=15, null=True),
        ),
    ]
