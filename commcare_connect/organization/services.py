"""Services that write the organization app's models. Its pages and its API both call them (ADR-0015)."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.utils.translation import gettext

from commcare_connect.organization.models import Contact

CONTACT_FIELDS = ("organization", "name", "title", "email", "phone", "is_main_poc", "notes")


def contacts_visible_to(user):
    """The contacts `user` may see: all of them with directory access, none otherwise."""
    if not user.can_access_organization_directory:
        return Contact.objects.none()
    return Contact.objects.all()


def create_contact(user, **values):
    """Adds a contact with the given `CONTACT_FIELDS`, of which `organization`, `name` and `email` are required.

    A new main contact becomes its organization's only one.
    """
    _check_access(user)
    _check_fields("create_contact", values)
    contact = Contact(**values, created_by=user.email)
    contact.email = _checked_email(values["email"], contact)
    return _save(user, contact)


def update_contact(user, contact, **values):
    """Changes the given `CONTACT_FIELDS` of `contact`. An archived contact can't become the main contact."""
    _check_access(user)
    _check_fields("update_contact", values)
    if contact.is_archived and values.get("is_main_poc"):
        raise ValidationError(
            {"is_main_poc": gettext("An archived contact can't be the main point of contact. Restore it first.")}
        )
    if "email" in values and values["email"].strip().lower() != contact.email.lower():
        values["email"] = _checked_email(values["email"], contact)
    for field, value in values.items():
        setattr(contact, field, value)
    return _save(user, contact)


def archive_contact(user, contact):
    """Archives `contact`. An archived contact can't be the main contact, so its organization is left without one."""
    return _set_archived(user, contact, True)


def restore_contact(user, contact):
    """Restores an archived contact. It stays unmarked as the main contact."""
    return _set_archived(user, contact, False)


def check_contact_email(email, contact=None):
    """The stripped `email`, or a ValidationError if another contact already has it, in any case."""
    email = email.strip()
    existing = Contact.objects.filter(email__iexact=email).select_related("organization")
    if contact and contact.pk:
        existing = existing.exclude(pk=contact.pk)
    if owner := existing.first():
        if owner.is_archived:
            message = gettext("This email already belongs to %(name)s (archived) at %(organization)s.")
        else:
            message = gettext("This email already belongs to %(name)s at %(organization)s.")
        raise ValidationError(message, params={"name": owner.name, "organization": owner.organization.name})
    return email


def _check_access(user):
    """Only users with `llo_directory_management_access` may change contacts."""
    if not user.can_access_organization_directory:
        raise PermissionDenied


def _check_fields(service_name, values):
    if unknown := set(values) - set(CONTACT_FIELDS):
        raise TypeError(f"{service_name}() can't set {', '.join(sorted(unknown))}")


def _checked_email(email, contact):
    try:
        return check_contact_email(email, contact)
    except ValidationError as error:
        raise ValidationError({"email": error.messages})


def _save(user, contact):
    contact.modified_by = user.email
    contact.save()
    return contact


def _set_archived(user, contact, is_archived):
    _check_access(user)
    contact.is_archived = is_archived
    if is_archived:
        contact.is_main_poc = False
    contact.modified_by = user.email
    contact.save(update_fields=["is_archived", "is_main_poc", "modified_by", "date_modified"])
    return contact
