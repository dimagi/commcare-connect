import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):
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
        migrations.AlterField(
            model_name="completedworkinvoice",
            name="flw_amount_local",
            field=models.DecimalField(decimal_places=2, max_digits=15, default=0),
        ),
        migrations.AlterField(
            model_name="completedworkinvoice",
            name="flw_amount_usd",
            field=models.DecimalField(decimal_places=2, max_digits=15, default=0),
        ),
        migrations.AlterField(
            model_name="completedworkinvoice",
            name="org_amount_local",
            field=models.DecimalField(decimal_places=2, max_digits=15, default=0),
        ),
        migrations.AlterField(
            model_name="completedworkinvoice",
            name="org_amount_usd",
            field=models.DecimalField(decimal_places=2, max_digits=15, default=0),
        ),
        migrations.AlterField(
            model_name="completedwork",
            name="saved_payment_accrued_usd",
            field=models.DecimalField(
                decimal_places=2, default=0, help_text="Payment accrued for the FLW in USD.", max_digits=15
            ),
        ),
        migrations.AlterField(
            model_name="completedwork",
            name="saved_org_payment_accrued_usd",
            field=models.DecimalField(
                decimal_places=2, default=0, help_text="Payment accrued for the organization in USD.", max_digits=15
            ),
        ),
    ]
