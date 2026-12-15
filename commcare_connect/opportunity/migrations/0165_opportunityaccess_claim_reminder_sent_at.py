from django.db import migrations, models
from django.utils import timezone


def mark_finished_learners_as_reminded(apps, schema_editor):
    """Workers who finished learning before this deploy and never claimed don't get the new reminder.

    The old reminder fired on the third day after learning, so they either had it already or are long past it.
    """
    OpportunityAccess = apps.get_model("opportunity", "OpportunityAccess")
    OpportunityAccess.objects.filter(
        completed_learn_date__isnull=False,
        opportunityclaim__isnull=True,
        claim_reminder_sent_at__isnull=True,
    ).update(claim_reminder_sent_at=timezone.now())


class Migration(migrations.Migration):
    dependencies = [
        ("opportunity", "0164_uservisit_opportunity_visit_date_index"),
    ]

    operations = [
        migrations.AddField(
            model_name="opportunityaccess",
            name="claim_reminder_sent_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.RunPython(
            mark_finished_learners_as_reminded,
            # Unsetting the backfilled values would only make these workers due for a reminder again.
            migrations.RunPython.noop,
            hints={"run_on_secondary": False},
        ),
    ]
