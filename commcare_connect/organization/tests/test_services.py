import pytest
from django.core.exceptions import PermissionDenied, ValidationError

from commcare_connect.organization.services import (
    archive_contact,
    contacts_visible_to,
    create_contact,
    restore_contact,
    update_contact,
)
from commcare_connect.users.tests.factories import ContactFactory, OrganizationFactory

pytestmark = pytest.mark.django_db


def _create(user, organization, **values):
    return create_contact(user, organization=organization, name="Sam Otieno", email="sam@example.com", **values)


class TestCreateContact:
    def test_records_who_added_it(self, user_with_directory_access, organization):
        contact = _create(user_with_directory_access, organization)

        assert contact.created_by == contact.modified_by == user_with_directory_access.email

    def test_makes_it_the_only_main_contact(self, user_with_directory_access, organization):
        current_main = ContactFactory(organization=organization, is_main_poc=True)

        contact = _create(user_with_directory_access, organization, is_main_poc=True)

        current_main.refresh_from_db()
        assert contact.is_main_poc
        assert not current_main.is_main_poc

    @pytest.mark.parametrize("is_archived, expected", [(False, "Ada Obi at"), (True, "Ada Obi (archived) at")])
    def test_duplicate_email_is_refused(self, user_with_directory_access, organization, is_archived, expected):
        ContactFactory(name="Ada Obi", email="sam@example.com", is_archived=is_archived)

        with pytest.raises(ValidationError) as error:
            create_contact(
                user_with_directory_access, organization=organization, name="Sam", email=" SAM@example.com "
            )

        assert expected in error.value.message_dict["email"][0]


class TestUpdateContact:
    def test_keeps_its_own_email_in_another_case(self, user_with_directory_access):
        contact = ContactFactory(email="sam@example.com")

        update_contact(user_with_directory_access, contact, email="Sam@Example.com")

        contact.refresh_from_db()
        assert contact.email == "Sam@Example.com"
        assert contact.modified_by == user_with_directory_access.email

    def test_moving_a_main_contact_unmarks_the_target_organizations_main_contact(self, user_with_directory_access):
        contact = ContactFactory(is_main_poc=True)
        target_main = ContactFactory(is_main_poc=True)

        update_contact(user_with_directory_access, contact, organization=target_main.organization)

        target_main.refresh_from_db()
        assert not target_main.is_main_poc

    def test_archived_contact_cannot_become_main_contact(self, user_with_directory_access):
        contact = ContactFactory(is_archived=True)

        with pytest.raises(ValidationError) as error:
            update_contact(user_with_directory_access, contact, is_main_poc=True)

        assert "is_main_poc" in error.value.message_dict


class TestArchiveContact:
    def test_archive_unmarks_the_main_contact(self, user_with_directory_access):
        contact = ContactFactory(is_main_poc=True)

        archive_contact(user_with_directory_access, contact)

        contact.refresh_from_db()
        assert contact.is_archived
        assert not contact.is_main_poc
        assert contact.modified_by == user_with_directory_access.email

    def test_restore_leaves_it_unmarked(self, user_with_directory_access):
        contact = ContactFactory(is_archived=True)

        restore_contact(user_with_directory_access, contact)

        contact.refresh_from_db()
        assert not contact.is_archived
        assert not contact.is_main_poc


@pytest.mark.parametrize(
    "call",
    [
        lambda user: _create(user, OrganizationFactory()),
        lambda user: update_contact(user, ContactFactory(), name="Sam"),
        lambda user: archive_contact(user, ContactFactory()),
        lambda user: restore_contact(user, ContactFactory(is_archived=True)),
    ],
    ids=["create", "update", "archive", "restore"],
)
def test_services_refuse_users_without_directory_access(user, call):
    with pytest.raises(PermissionDenied):
        call(user)


def test_contacts_visible_to(user_with_directory_access, user):
    contact = ContactFactory()

    assert list(contacts_visible_to(user_with_directory_access)) == [contact]
    assert not contacts_visible_to(user).exists()


@pytest.mark.parametrize(
    "call",
    [
        lambda user: _create(user, OrganizationFactory(), is_archived=True),
        lambda user: update_contact(user, ContactFactory(), is_archived=True),
    ],
    ids=["create", "update"],
)
def test_services_reject_fields_they_do_not_set(user_with_directory_access, call):
    with pytest.raises(TypeError):
        call(user_with_directory_access)
