from datetime import timedelta
from importlib import import_module

import pytest
from django.apps import apps
from django.contrib.admin.models import CHANGE, DELETION, LogEntry
from django.contrib.contenttypes.models import ContentType
from django.utils import timezone

from commcare_connect.organization.models import Organization, OrganizationEvent, OrganizationMerge
from commcare_connect.users.tests.factories import OrganizationFactory, UserFactory

backfill_migration = import_module("commcare_connect.organization.migrations.0026_backfill_organization_merges")

pytestmark = pytest.mark.django_db


def _backfill():
    backfill_migration.backfill_organization_merges(apps, schema_editor=None)


def _log_admin_merge(admin, source, target, noun="organization"):
    """Logs and deletes ``source`` as the Django admin's merge action did before merges were recorded."""
    _log_source_deletion(admin, source)
    change = _log_merge_change(admin, source, target, noun)
    source.delete()
    return change


def _log_source_deletion(admin, source):
    LogEntry.objects.log_action(
        user_id=admin.pk,
        content_type_id=ContentType.objects.get_for_model(Organization).pk,
        object_id=source.pk,
        object_repr=str(source),
        action_flag=DELETION,
    )


def _log_merge_change(admin, source, target, noun="organization"):
    return LogEntry.objects.log_action(
        user_id=admin.pk,
        content_type_id=ContentType.objects.get_for_model(Organization).pk,
        object_id=target.pk,
        object_repr=str(target),
        action_flag=CHANGE,
        change_message=f"Merged {noun} {source.slug} into this one",
    )


def test_logged_merge_is_recorded():
    admin = UserFactory()
    source, target = OrganizationFactory(name="Source Organization"), OrganizationFactory()
    source_id, source_slug = source.id, source.slug
    logged_at = timezone.now() - timedelta(days=30)
    change = _log_admin_merge(admin, source, target)
    LogEntry.objects.filter(pk=change.pk).update(action_time=logged_at)

    _backfill()

    record = OrganizationMerge.objects.get()
    assert (record.source_id, record.source_slug, record.source_name) == (
        source_id,
        source_slug,
        "Source Organization",
    )
    assert (record.target_id, record.target_slug) == (target.id, target.slug)
    assert record.merged_by == admin
    assert record.merged_at == logged_at


def test_merge_logged_with_the_earlier_workspace_wording_is_recorded():
    source, target = OrganizationFactory(), OrganizationFactory()
    source_id = source.id
    _log_admin_merge(UserFactory(), source, target, noun="workspace")

    _backfill()

    assert list(OrganizationMerge.objects.values_list("source_id", "target_id")) == [(source_id, target.id)]


def test_merges_whose_log_entries_interleave_are_both_recorded():
    admin = UserFactory()
    first, second, target = OrganizationFactory(), OrganizationFactory(), OrganizationFactory()
    first_id, second_id = first.id, second.id
    _log_source_deletion(admin, first)
    _log_source_deletion(admin, second)
    _log_merge_change(admin, first, target)
    _log_merge_change(admin, second, target)
    first.delete()
    second.delete()

    _backfill()

    assert sorted(OrganizationMerge.objects.values_list("source_id", flat=True)) == sorted([first_id, second_id])


def test_merge_from_before_organization_history_is_named_by_its_slug():
    admin = UserFactory()
    source, target = OrganizationFactory(name="Source Organization"), OrganizationFactory()
    source_id, source_slug = source.id, source.slug
    _log_admin_merge(admin, source, target)
    OrganizationEvent.objects.filter(id=source_id).delete()

    _backfill()

    assert OrganizationMerge.objects.get().source_name == source_slug


def test_merge_into_an_organization_merged_later_keeps_its_slug():
    admin = UserFactory()
    first, second, final = OrganizationFactory(), OrganizationFactory(), OrganizationFactory()
    second_id, second_slug = second.id, second.slug
    _log_admin_merge(admin, first, second)
    _log_admin_merge(admin, second, final)

    _backfill()

    first_merge, second_merge = OrganizationMerge.objects.order_by("id")
    assert (first_merge.target_id, first_merge.target_slug) == (second_id, second_slug)
    assert second_merge.source_id == second_id


def test_plain_deletion_is_not_taken_for_a_merge():
    admin = UserFactory()
    deleted, source, target = OrganizationFactory(), OrganizationFactory(), OrganizationFactory()
    LogEntry.objects.log_action(
        user_id=admin.pk,
        content_type_id=ContentType.objects.get_for_model(Organization).pk,
        object_id=deleted.pk,
        object_repr=str(deleted),
        action_flag=DELETION,
    )
    deleted.delete()
    source_id = source.id
    _log_admin_merge(admin, source, target)

    _backfill()

    assert list(OrganizationMerge.objects.values_list("source_id", flat=True)) == [source_id]


def test_deletion_of_a_different_organization_is_not_paired_with_a_merge():
    admin = UserFactory()
    deleted, target = OrganizationFactory(), OrganizationFactory()
    content_type_id = ContentType.objects.get_for_model(Organization).pk
    LogEntry.objects.log_action(
        user_id=admin.pk,
        content_type_id=content_type_id,
        object_id=deleted.pk,
        object_repr=str(deleted),
        action_flag=DELETION,
    )
    LogEntry.objects.log_action(
        user_id=admin.pk,
        content_type_id=content_type_id,
        object_id=target.pk,
        object_repr=str(target),
        action_flag=CHANGE,
        change_message="Merged organization some-other-organization into this one",
    )

    _backfill()

    assert not OrganizationMerge.objects.exists()


def test_recorded_merges_are_not_duplicated():
    admin = UserFactory()
    source, target = OrganizationFactory(), OrganizationFactory()
    _log_admin_merge(admin, source, target)
    _backfill()

    _backfill()

    assert OrganizationMerge.objects.count() == 1


def test_merge_of_a_source_whose_slug_the_admin_log_cut_short_is_recorded():
    admin = UserFactory()
    # The admin log keeps the first 200 characters of the deleted organization's name, here its slug.
    source, target = OrganizationFactory(), OrganizationFactory()
    Organization.objects.filter(pk=source.pk).update(slug="s" * 230)
    source.refresh_from_db()
    _log_admin_merge(admin, source, target)

    _backfill()

    assert OrganizationMerge.objects.get().source_slug == "s" * 230


def test_source_already_recorded_is_skipped():
    admin = UserFactory()
    source, target = OrganizationFactory(), OrganizationFactory()
    OrganizationMerge.objects.create(
        source_id=source.id, source_slug=source.slug, source_name=source.name, target_id=0, target_slug="elsewhere"
    )
    _log_admin_merge(admin, source, target)

    _backfill()

    assert list(OrganizationMerge.objects.values_list("target_slug", flat=True)) == ["elsewhere"]
