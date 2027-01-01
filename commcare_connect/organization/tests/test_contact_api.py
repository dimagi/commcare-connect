import pytest
from django.urls import reverse

from commcare_connect.organization.models import Contact, ContactEvent
from commcare_connect.users.tests.factories import ContactFactory, OrganizationFactory
from commcare_connect.utils.tests.api import add_token_credentials

pytestmark = pytest.mark.django_db

LIST_URL = reverse("api:contact_list")


def _detail_url(contact, name="api:contact_detail"):
    return reverse(name, kwargs={"contact_id": contact.contact_id})


@pytest.fixture
def directory_client(api_client, user_with_directory_access):
    add_token_credentials(api_client, user_with_directory_access)
    return api_client


@pytest.fixture
def read_only_client(api_client, user_with_directory_access):
    add_token_credentials(api_client, user_with_directory_access, scope="read")
    return api_client


def _listed_names(client, **params):
    response = client.get(LIST_URL, params)
    assert response.status_code == 200
    return sorted(contact["name"] for contact in response.json()["results"])


class TestList:
    def test_filters_like_the_directory(self, directory_client):
        ContactFactory(name="Ada", is_main_poc=True, email="ada@example.com")
        ContactFactory(name="Bo")
        ContactFactory(name="Archived", is_archived=True)
        ContactFactory(name="Test Org Contact", organization=OrganizationFactory(is_test=True))

        assert _listed_names(directory_client) == ["Ada", "Bo"]
        assert _listed_names(directory_client, archived="on") == ["Archived"]
        assert _listed_names(directory_client, search="ada@") == ["Ada"]
        assert _listed_names(directory_client, main_poc="on") == ["Ada"]

    def test_pages_by_last_id(self, directory_client):
        first, second = ContactFactory(), ContactFactory()

        response = directory_client.get(LIST_URL, {"page_size": 1})
        next_page = directory_client.get(response.json()["next"])

        assert [row["contact_id"] for row in response.json()["results"]] == [str(first.contact_id)]
        assert [row["contact_id"] for row in next_page.json()["results"]] == [str(second.contact_id)]


class TestCreate:
    def test_returns_the_contact(self, directory_client, organization):
        response = directory_client.post(
            LIST_URL, {"organization": organization.id, "name": "Sam", "email": "sam@example.com"}, format="json"
        )

        assert response.status_code == 201
        contact = Contact.objects.get(contact_id=response.json()["contact_id"])
        assert response.json()["organization_slug"] == organization.slug
        assert (contact.name, contact.organization) == ("Sam", organization)

    def test_records_the_caller_in_history(self, directory_client, organization, user_with_directory_access):
        response = directory_client.post(
            LIST_URL, {"organization": organization.id, "name": "Sam", "email": "sam@example.com"}, format="json"
        )

        event = ContactEvent.objects.get(contact_id=response.json()["contact_id"], pgh_label="insert")
        assert event.pgh_context.metadata["user"] == user_with_directory_access.pk

    def test_duplicate_email_is_400_naming_the_existing_contact(self, directory_client, organization):
        ContactFactory(name="Ada Obi", email="sam@example.com")

        response = directory_client.post(
            LIST_URL, {"organization": organization.id, "name": "Sam", "email": "SAM@example.com"}, format="json"
        )

        assert response.status_code == 400
        assert "Ada Obi" in response.json()["email"][0]


class TestDetail:
    def test_get(self, directory_client):
        contact = ContactFactory()

        response = directory_client.get(_detail_url(contact))

        assert response.json()["email"] == contact.email

    def test_patch_updates_only_given_fields(self, directory_client):
        contact = ContactFactory(title="Director")

        response = directory_client.patch(_detail_url(contact), {"phone": "+254 700 000 000"}, format="json")

        assert response.status_code == 200
        contact.refresh_from_db()
        assert (contact.phone, contact.title) == ("+254 700 000 000", "Director")

    def test_patch_ignores_read_only_fields(self, directory_client):
        contact = ContactFactory()
        contact_id = contact.contact_id

        directory_client.patch(
            _detail_url(contact),
            {"is_archived": True, "contact_id": "00000000-0000-0000-0000-000000000000"},
            format="json",
        )

        contact.refresh_from_db()
        assert (contact.is_archived, contact.contact_id) == (False, contact_id)

    def test_patch_making_an_archived_contact_main_is_400(self, directory_client):
        contact = ContactFactory(is_archived=True)

        response = directory_client.patch(_detail_url(contact), {"is_main_poc": True}, format="json")

        assert response.status_code == 400
        assert "is_main_poc" in response.json()

    def test_unknown_contact_is_404(self, directory_client):
        response = directory_client.get(_detail_url(ContactFactory.build()))

        assert response.status_code == 404


def test_archive_and_restore(directory_client):
    contact = ContactFactory(is_main_poc=True)

    archived = directory_client.post(_detail_url(contact, "api:contact_archive"))
    restored = directory_client.post(_detail_url(contact, "api:contact_restore"))

    assert archived.json()["is_archived"] is True
    assert archived.json()["is_main_poc"] is False
    assert (restored.json()["is_archived"], restored.json()["is_main_poc"]) == (False, False)


class TestAccess:
    def test_read_only_token_cannot_write(self, read_only_client, organization):
        contact = ContactFactory()

        responses = [
            read_only_client.post(LIST_URL, {"organization": organization.id, "name": "S", "email": "s@example.com"}),
            read_only_client.patch(_detail_url(contact), {"name": "New"}),
            read_only_client.post(_detail_url(contact, "api:contact_archive")),
        ]

        assert [response.status_code for response in responses] == [403, 403, 403]
        assert read_only_client.get(LIST_URL).status_code == 200

    def test_export_token_can_read_but_not_write(self, api_client, user_with_directory_access, organization):
        add_token_credentials(api_client, user_with_directory_access, scope="export")

        response = api_client.post(LIST_URL, {"organization": organization.id, "name": "S", "email": "s@example.com"})

        assert api_client.get(LIST_URL).status_code == 200
        assert response.status_code == 403

    def test_user_without_directory_access_is_forbidden(self, api_client, user):
        add_token_credentials(api_client, user)

        assert api_client.get(LIST_URL).status_code == 403

    def test_session_login_is_refused(self, api_client, user_with_directory_access):
        api_client.force_login(user_with_directory_access)

        assert api_client.get(LIST_URL).status_code == 403

    def test_missing_token_is_401(self, api_client):
        assert api_client.get(LIST_URL).status_code == 401
