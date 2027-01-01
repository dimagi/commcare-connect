import datetime

import pytest
from django.contrib.auth.models import Permission
from django.urls import reverse
from rest_framework.request import Request

from commcare_connect.data_export.tests.helpers import add_export_credentials, add_v2_header
from commcare_connect.data_export.views.base import filter_modified_since
from commcare_connect.opportunity.models import Country
from commcare_connect.organization.merge import merge_organizations
from commcare_connect.organization.models import Contact, Organization, OrganizationStatus, PrimarySector
from commcare_connect.users.tests.factories import ContactFactory, OrganizationFactory, UserFactory
from commcare_connect.utils.tests.api import add_token_credentials


@pytest.fixture
def v2_llo_directory_management_client(api_client, user):
    """An export client whose user holds the llo_directory_management_access permission."""
    user.user_permissions.add(Permission.objects.get(codename="llo_directory_management_access"))
    add_export_credentials(api_client, user)
    add_v2_header(api_client)
    return api_client


@pytest.mark.django_db
class TestOrganizationDataView:
    @property
    def url(self):
        return reverse("data_export:organization_data")

    def test_returns_organization_fields(self, v2_llo_directory_management_client):
        org = OrganizationFactory(status=OrganizationStatus.ACTIVE, contact_emails="one@example.com")
        country = Country.objects.first()
        sector = PrimarySector.objects.create(name="Health", slug="health", description="")
        org.countries.add(country)
        org.primary_sectors.add(sector)

        response = v2_llo_directory_management_client.get(self.url)

        assert response.status_code == 200
        row = next(row for row in response.json()["results"] if row["id"] == org.id)
        assert row["slug"] == org.slug
        assert row["status"] == OrganizationStatus.ACTIVE
        assert row["countries"] == [country.code]
        assert row["primary_sectors"] == ["health"]
        assert row["contact_emails"] == "one@example.com"
        assert "members" not in row

    def test_without_llo_directory_management_access_is_forbidden(self, v2_export_client):
        assert v2_export_client.get(self.url).status_code == 403

    def test_requires_a_token(self, api_client):
        add_v2_header(api_client)
        assert api_client.get(self.url).status_code == 401

    def test_requires_export_scope(self, api_client, user):
        user.user_permissions.add(Permission.objects.get(codename="llo_directory_management_access"))
        add_token_credentials(api_client=api_client, user=user, token="no-export", scope="read write")
        add_v2_header(api_client)
        assert api_client.get(self.url).status_code == 403

    @pytest.mark.parametrize("modified_since", ["2026-06-01T00:00:00+00:00", "2026-06-01T00:00:00"])
    def test_modified_since_returns_later_changes(self, v2_llo_directory_management_client, modified_since):
        old, new = OrganizationFactory(), OrganizationFactory()
        Organization.objects.filter(pk=old.pk).update(
            date_modified=datetime.datetime(2026, 5, 31, 23, 0, tzinfo=datetime.UTC)
        )
        Organization.objects.filter(pk=new.pk).update(
            date_modified=datetime.datetime(2026, 6, 1, 1, 0, tzinfo=datetime.UTC)
        )

        response = v2_llo_directory_management_client.get(self.url, {"modified_since": modified_since})

        assert response.status_code == 200
        assert [row["id"] for row in response.json()["results"]] == [new.id]

    @pytest.mark.parametrize("modified_since", ["yesterday", ""])
    def test_invalid_modified_since_is_rejected(self, v2_llo_directory_management_client, modified_since):
        response = v2_llo_directory_management_client.get(self.url, {"modified_since": modified_since})
        assert response.status_code == 400
        assert "modified_since" in response.json()


@pytest.mark.django_db
def test_filter_modified_since_includes_rows_changed_at_the_cutoff(api_rf):
    cutoff = datetime.datetime(2026, 6, 1, tzinfo=datetime.UTC)
    before, at, after = OrganizationFactory(), OrganizationFactory(), OrganizationFactory()
    for organization, changed_at in [
        (before, cutoff - datetime.timedelta(microseconds=1)),
        (at, cutoff),
        (after, cutoff + datetime.timedelta(microseconds=1)),
    ]:
        Organization.objects.filter(pk=organization.pk).update(date_modified=changed_at)
    request = Request(api_rf.get("/", {"modified_since": cutoff.isoformat()}))

    filtered = filter_modified_since(request, Organization.objects.order_by("pk"))

    assert list(filtered) == [at, after]


@pytest.mark.django_db
class TestOrganizationMergeDataView:
    @property
    def url(self):
        return reverse("data_export:organization_merge_data")

    def test_returns_merges_in_order(self, v2_llo_directory_management_client):
        first, second, target = OrganizationFactory(), OrganizationFactory(), OrganizationFactory()
        merge_organizations(first, target, merged_by=UserFactory())
        merge_organizations(second, target, merged_by=UserFactory())

        response = v2_llo_directory_management_client.get(self.url)

        assert response.status_code == 200
        rows = response.json()["results"]
        assert [row["source_slug"] for row in rows] == [first.slug, second.slug]
        expected_fields = {"id", "source_id", "source_slug", "source_name", "target_id", "target_slug", "merged_at"}
        assert set(rows[0]) == expected_fields

    def test_without_llo_directory_management_access_is_forbidden(self, v2_export_client):
        assert v2_export_client.get(self.url).status_code == 403


@pytest.mark.django_db
class TestContactDataView:
    @property
    def url(self):
        return reverse("data_export:contact_data")

    def test_returns_contact_fields(self, v2_llo_directory_management_client):
        contact = ContactFactory(title="Director", phone="+254700000000", is_main_poc=True, notes="Prefers email")
        archived = ContactFactory(is_archived=True)

        response = v2_llo_directory_management_client.get(self.url)

        assert response.status_code == 200
        rows = {row["contact_id"]: row for row in response.json()["results"]}
        row = rows[str(contact.contact_id)]
        assert (row["organization_id"], row["organization"]) == (contact.organization_id, contact.organization.slug)
        assert (row["name"], row["email"], row["title"]) == (contact.name, contact.email, "Director")
        assert (row["phone"], row["notes"]) == ("+254700000000", "Prefers email")
        assert row["is_main_poc"] is True
        assert rows[str(archived.contact_id)]["is_archived"] is True

    def test_without_llo_directory_management_access_is_forbidden(self, v2_export_client):
        assert v2_export_client.get(self.url).status_code == 403

    def test_modified_since_returns_later_changes(self, v2_llo_directory_management_client):
        old, new = ContactFactory(), ContactFactory()
        utc = datetime.UTC
        Contact.objects.filter(pk=old.pk).update(date_modified=datetime.datetime(2026, 5, 31, tzinfo=utc))
        Contact.objects.filter(pk=new.pk).update(date_modified=datetime.datetime(2026, 6, 2, tzinfo=utc))

        response = v2_llo_directory_management_client.get(self.url, {"modified_since": "2026-06-01T00:00:00Z"})

        assert response.status_code == 200
        assert [row["contact_id"] for row in response.json()["results"]] == [str(new.contact_id)]


def test_llo_entity_is_deprecated_in_schema(admin_client):
    # The export's v2-only views appear only in the 2.0 schema.
    response = admin_client.get(reverse("api-schema"), HTTP_ACCEPT="application/vnd.oai.openapi+json; version=2.0")
    assert response.json()["paths"]["/export/llo_entity/"]["get"]["deprecated"] is True
