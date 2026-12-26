import pytest
from django.contrib.admin.helpers import ACTION_CHECKBOX_NAME
from django.contrib.admin.sites import site
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied
from django.test import RequestFactory
from django.urls import reverse

from commcare_connect.commcarehq.tests.factories import HQServerFactory
from commcare_connect.flags.tests.factories import FlagFactory
from commcare_connect.opportunity.tests.factories import CommCareAppFactory, OpportunityFactory
from commcare_connect.organization.admin import (
    MERGE_ACTION,
    OrganizationAdmin,
    OrganizationMergeForm,
    merge_preview,
)
from commcare_connect.organization.models import Organization, OrganizationMerge
from commcare_connect.users.tests.factories import OrganizationFactory, UserFactory

pytestmark = pytest.mark.django_db


@pytest.fixture
def source():
    return OrganizationFactory(name="Source Organization")


@pytest.fixture
def target():
    return OrganizationFactory(name="Target Organization")


def _selected(*organizations):
    return Organization.objects.filter(pk__in=[org.pk for org in organizations])


class TestOrganizationMergeForm:
    def test_source_is_whichever_selected_organization_was_not_chosen(self, source, target):
        form = OrganizationMergeForm(data={"target": target.pk}, selected=_selected(source, target))

        assert form.is_valid(), form.errors
        assert form.source_and_target() == (source, target)

    def test_target_outside_the_selection_is_rejected(self, source, target):
        """A forged POST must not retarget an organization the admin never reviewed."""
        unreviewed = OrganizationFactory(name="Unreviewed Organization")

        form = OrganizationMergeForm(data={"target": unreviewed.pk}, selected=_selected(source, target))

        assert not form.is_valid()
        assert "target" in form.errors


class TestMergePreview:
    def test_profile_rows_pair_each_field_across_both_organizations(self, source, target):
        preview = merge_preview(source, target)

        assert ("Name", [source.name, target.name]) in preview["profile_rows"]

    def test_count_rows_pair_each_relation_across_both_organizations(self, source, target):
        OpportunityFactory(organization=source)

        preview = merge_preview(source, target)

        assert ("opportunity.Opportunity.organization", [1, 0]) in preview["count_rows"]

    def test_flag_names_are_listed_because_flags_are_never_transferred(self, source, target):
        flag = FlagFactory(name="a-source-only-flag")
        flag.organizations.add(source)

        preview = merge_preview(source, target)

        assert preview["flag_names"] == [["a-source-only-flag"], []]


def _run_action(client, organizations, **extra):
    return client.post(
        reverse("admin:organization_organization_changelist"),
        data={
            "action": MERGE_ACTION,
            ACTION_CHECKBOX_NAME: [organization.pk for organization in organizations],
            **extra,
        },
    )


class TestMergeActionConfirmation:
    def test_confirmation_page_shows_both_organizations_and_merges_nothing_yet(self, admin_client, source, target):
        response = _run_action(admin_client, [source, target])

        content = response.content.decode()
        assert response.status_code == 200
        assert source.name in content
        assert target.name in content
        assert Organization.objects.filter(pk__in=[source.pk, target.pk]).count() == 2

    @pytest.mark.parametrize("selection_size", [1, 3])
    def test_a_selection_that_is_not_a_pair_is_refused(self, admin_client, selection_size):
        organizations = [OrganizationFactory() for _ in range(selection_size)]

        response = _run_action(admin_client, organizations)

        assert response.status_code == 302
        assert Organization.objects.filter(pk__in=[o.pk for o in organizations]).count() == selection_size


class TestMergeActionExecution:
    def test_confirming_merges_the_source_into_the_chosen_target(self, admin_client, admin_user, source, target):
        opportunity = OpportunityFactory(organization=source)

        response = _run_action(admin_client, [source, target], confirm="yes", target=target.pk)

        assert response.status_code == 302
        assert not Organization.objects.filter(pk=source.pk).exists()
        opportunity.refresh_from_db()
        assert opportunity.organization == target
        assert OrganizationMerge.objects.get().merged_by == admin_user

    def test_a_refused_merge_reports_the_reason_and_changes_nothing(self, admin_client, source, target):
        shared = dict(cc_app_id="shared-app", cc_domain="shared-domain", hq_server=HQServerFactory())
        CommCareAppFactory(organization=source, **shared)
        CommCareAppFactory(organization=target, **shared)

        response = _run_action(admin_client, [source, target], confirm="yes", target=target.pk)

        assert response.status_code == 302
        assert Organization.objects.filter(pk__in=[source.pk, target.pk]).count() == 2
        messages = [str(m) for m in response.wsgi_request._messages]
        assert any("shared-domain/shared-app" in message for message in messages)


@pytest.fixture
def staff_client(client):
    staff = UserFactory(username="staff_member", is_staff=True)
    staff.user_permissions.set(Permission.objects.filter(content_type=ContentType.objects.get_for_model(Organization)))
    client.force_login(staff)
    return client


class TestMergeActionRequiresSuperuser:
    def test_the_action_is_offered_to_superusers_only(self, admin_user):
        admin = OrganizationAdmin(Organization, site)
        staff = UserFactory(username="staff_member", is_staff=True)
        request = RequestFactory().get(reverse("admin:organization_organization_changelist"))

        request.user = staff
        assert MERGE_ACTION not in admin.get_actions(request)

        request.user = admin_user
        assert MERGE_ACTION in admin.get_actions(request)

    def test_a_staff_member_cannot_run_the_action_from_the_changelist(self, staff_client, source, target):
        opportunity = OpportunityFactory(organization=source)

        _run_action(staff_client, [source, target], confirm="yes", target=target.pk)

        assert Organization.objects.filter(pk__in=[source.pk, target.pk]).count() == 2
        opportunity.refresh_from_db()
        assert opportunity.organization == source

    def test_calling_the_action_directly_as_a_staff_member_is_denied(self, source, target):
        admin = OrganizationAdmin(Organization, site)
        request = RequestFactory().post(reverse("admin:organization_organization_changelist"))
        request.user = UserFactory(username="staff_member", is_staff=True)

        with pytest.raises(PermissionDenied):
            admin.merge_workspaces(request, _selected(source, target))

        assert Organization.objects.filter(pk__in=[source.pk, target.pk]).count() == 2


class TestOrganizationChangeForm:
    def test_countries_and_sectors_can_be_edited(self, admin_client, source):
        response = admin_client.get(reverse("admin:organization_organization_change", args=(source.pk,)))

        assert {"countries", "primary_sectors"} <= set(response.context["adminform"].form.fields)


@pytest.mark.parametrize(
    "event_admin",
    ["organizationevent", "contactevent", "organizationcountryevent", "organizationprimarysectorevent"],
)
def test_history_of_a_deleted_organization_is_still_listed(admin_client, source, event_admin):
    source.contacts.create(name="Grace Wanjiru", email="grace@example.com")
    source.countries.add("KEN")
    source.primary_sectors.create(name="Health", slug="health", description="")
    source.delete()

    response = admin_client.get(reverse(f"admin:organization_{event_admin}_changelist"))

    assert response.status_code == 200
    assert "delete" in [event.pgh_label for event in response.context["cl"].result_list]


class TestEventChanges:
    @pytest.mark.parametrize(
        "label, expected",
        [
            ("update", "Name: Source Organization → Renamed Organization; Status: — → Active"),
            ("insert", "—"),
        ],
    )
    def test_an_organization_event_page_shows_its_changes(self, admin_client, source, label, expected):
        source.name = "Renamed Organization"
        source.status = "active"
        source.save()
        event = source.events.get(pgh_label=label)

        response = admin_client.get(reverse("admin:organization_organizationevent_change", args=(event.pk,)))

        assert _changes_shown(response) == expected

    def test_a_contact_event_page_shows_its_changes(self, admin_client, source):
        contact = source.contacts.create(name="Grace Wanjiru", email="grace@example.com")
        contact.is_main_poc = True
        contact.save()
        event = contact.events.latest("pgh_id")

        response = admin_client.get(reverse("admin:organization_contactevent_change", args=(event.pk,)))

        assert _changes_shown(response) == "Is main poc: No → Yes"

    def test_long_values_are_shown_in_full(self, admin_client, source):
        shared_start = "x" * 60
        source.notes = f"{shared_start} first"
        source.save()
        source.notes = f"{shared_start} second"
        source.save()
        event = source.events.latest("pgh_id")

        response = admin_client.get(reverse("admin:organization_organizationevent_change", args=(event.pk,)))

        assert _changes_shown(response) == f"Notes: {shared_start} first → {shared_start} second"


def _changes_shown(response):
    """The rendered value of the read-only Changes field on an admin change page."""
    for fieldset in response.context["adminform"]:
        for line in fieldset:
            for field in line:
                if field.field["name"] == "changes":
                    return field.contents()
    return None
