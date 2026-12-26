import re

from django.db import migrations
from django.db.models import Q

# The change message the Django admin's merge action logged on the target organization.
MERGE_MESSAGE_PREFIX = "Merged organization "
MERGE_MESSAGE = re.compile(rf"^{MERGE_MESSAGE_PREFIX}(?P<source_slug>[-\w]+) into this one$")
# LogEntry.action_flag values, as django.contrib.admin.models defines them.
CHANGE = 2
DELETION = 3


def backfill_organization_merges(apps, schema_editor):
    """Records the merges the Django admin logged before OrganizationMerge existed.

    For each merge the admin logged a deletion of the source (its id, with its slug as the entry's name), then a change
    on the target naming the source's slug; a pair whose slugs differ is not a merge. The admin who logged them merged
    them. The source's name comes from its deletion in the organization history, which started after merging did; the
    slug stands in for it before then. A merge whose target no longer exists, other than through a later merge, is
    skipped.
    """
    ContentType = apps.get_model("contenttypes", "ContentType")
    Organization = apps.get_model("organization", "Organization")
    OrganizationEvent = apps.get_model("organization", "OrganizationEvent")
    OrganizationMerge = apps.get_model("organization", "OrganizationMerge")

    content_type = ContentType.objects.filter(app_label="organization", model="organization").first()
    if content_type is None:
        return

    merges = _logged_merges(apps.get_model("admin", "LogEntry"), content_type)
    source_slugs = {merge["source_id"]: merge["source_slug"] for merge in merges}
    slugs = {**source_slugs, **dict(Organization.objects.values_list("id", "slug"))}
    source_deletions = OrganizationEvent.objects.filter(pgh_label="delete", id__in=source_slugs).order_by("pgh_id")
    names = dict(source_deletions.values_list("id", "name"))
    for merge in merges:
        target_slug = slugs.get(merge["target_id"])
        already_recorded = OrganizationMerge.objects.filter(
            source_id=merge["source_id"], target_id=merge["target_id"]
        ).exists()
        if target_slug is None or already_recorded:
            continue
        record = OrganizationMerge.objects.create(
            source_id=merge["source_id"],
            source_slug=merge["source_slug"],
            source_name=names.get(merge["source_id"], merge["source_slug"]),
            target_id=merge["target_id"],
            target_slug=target_slug,
            merged_by_id=merge["merged_by_id"],
        )
        # merged_at is set on create; the update gives it the time the merge was logged.
        OrganizationMerge.objects.filter(pk=record.pk).update(merged_at=merge["merged_at"])


def _logged_merges(LogEntry, content_type):
    """The logged merges in the order they happened, each pairing a merge's change entry with the deletion entry the
    same user logged just before it."""
    merges = []
    last_deletion_by_user = {}
    merge_entries = Q(action_flag=CHANGE, change_message__startswith=MERGE_MESSAGE_PREFIX)
    entries = LogEntry.objects.filter(Q(action_flag=DELETION) | merge_entries, content_type=content_type)
    for entry in entries.order_by("id").iterator():
        if entry.action_flag == DELETION:
            last_deletion_by_user[entry.user_id] = entry
        elif entry.action_flag == CHANGE:
            merges.append(_paired_merge(entry, last_deletion_by_user.pop(entry.user_id, None)))
    return [merge for merge in merges if merge]


def _paired_merge(change, deletion):
    """The merge a change entry logged, using the deletion entry before it for the source's id, or None if the pair
    does not describe a merge."""
    match = MERGE_MESSAGE.match(change.change_message)
    if not (match and deletion and deletion.object_repr == match["source_slug"]):
        return None
    return {
        "source_id": int(deletion.object_id),
        "source_slug": match["source_slug"],
        "target_id": int(change.object_id),
        "merged_by_id": change.user_id,
        "merged_at": change.action_time,
    }


class Migration(migrations.Migration):
    dependencies = [
        ("admin", "0003_logentry_add_action_flag_choices"),
        ("contenttypes", "0002_remove_content_type_name"),
        ("organization", "0025_organizationmerge"),
    ]

    operations = [
        migrations.RunPython(
            backfill_organization_merges, migrations.RunPython.noop, hints={"run_on_secondary": False}
        ),
    ]
