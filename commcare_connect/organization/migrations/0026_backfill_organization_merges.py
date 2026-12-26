import re

from django.db import migrations
from django.db.models import Q

# The change message the Django admin's merge action logged on the target organization; it said "workspace" before
# organizations were renamed.
MERGE_MESSAGE_PREFIXES = ("Merged organization ", "Merged workspace ")
MERGE_MESSAGE = re.compile(r"^Merged (?:organization|workspace) (?P<source_slug>[-\w]+) into this one$")
# LogEntry.object_repr's length: the admin log keeps only the first 200 characters of a deleted organization's slug.
LOGGED_NAME_LENGTH = 200
# LogEntry.action_flag values, as django.contrib.admin.models defines them.
CHANGE = 2
DELETION = 3


def backfill_organization_merges(apps, schema_editor):
    """Records the merges the Django admin logged before OrganizationMerge existed.

    For each merge the admin logged a deletion of the source (its id, with its slug as the entry's name), then a change
    on the target naming the source's slug; the two are paired by user and slug. The admin who logged them merged
    them. The source's name comes from its deletion in the organization history, which started after merging did; the
    slug stands in for it before then. A merge is skipped if its source is already recorded, or if its target was later
    deleted without being merged into another organization.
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
        already_recorded = OrganizationMerge.objects.filter(source_id=merge["source_id"]).exists()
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
    """The logged merges in the order they happened, each pairing a merge's change entry with the latest deletion
    entry the same user logged for the source's slug."""
    merges = []
    deletions_by_user_and_slug = {}
    merge_entries = Q(action_flag=CHANGE) & _starts_with_any("change_message", MERGE_MESSAGE_PREFIXES)
    entries = LogEntry.objects.filter(Q(action_flag=DELETION) | merge_entries, content_type=content_type)
    for entry in entries.order_by("id").iterator():
        if entry.action_flag == DELETION:
            deletions_by_user_and_slug[entry.user_id, entry.object_repr] = entry
        elif entry.action_flag == CHANGE:
            merges.append(_paired_merge(entry, deletions_by_user_and_slug))
    return [merge for merge in merges if merge]


def _starts_with_any(field, prefixes):
    condition = Q()
    for prefix in prefixes:
        condition |= Q(**{f"{field}__startswith": prefix})
    return condition


def _paired_merge(change, deletions_by_user_and_slug):
    """The merge a change entry logged, taking the source's id from its deletion entry, or None if the change has no
    matching deletion."""
    match = MERGE_MESSAGE.match(change.change_message)
    logged_slug = match and match["source_slug"][:LOGGED_NAME_LENGTH]
    deletion = match and deletions_by_user_and_slug.pop((change.user_id, logged_slug), None)
    if not deletion:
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
