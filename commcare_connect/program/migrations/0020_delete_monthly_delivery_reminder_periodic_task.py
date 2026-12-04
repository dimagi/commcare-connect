from django.db import migrations


def delete_monthly_delivery_reminder_periodic_task(apps, schema_editor):
    PeriodicTask = apps.get_model("django_celery_beat", "PeriodicTask")
    PeriodicTask.objects.filter(
        name="send_monthly_delivery_reminder",
        task="commcare_connect.program.tasks.send_monthly_delivery_reminder_email",
    ).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("program", "0019_merge_20260910_0947"),
        ("django_celery_beat", "0019_alter_periodictasks_options"),
    ]

    operations = [
        migrations.RunPython(
            delete_monthly_delivery_reminder_periodic_task,
            migrations.RunPython.noop,
            hints={"run_on_secondary": False},
        )
    ]
