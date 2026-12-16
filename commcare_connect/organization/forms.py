from operator import attrgetter

from allauth.account.forms import SetPasswordForm
from crispy_forms import helper, layout
from django import forms
from django.core.exceptions import ValidationError
from django.core.validators import EmailValidator, URLValidator
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy

from commcare_connect.opportunity.forms import CHECKBOX_CLASS
from commcare_connect.opportunity.tables import value_with_icon_tooltip
from commcare_connect.organization.models import (
    ORGANIZATION_STATUS_DEFINITIONS,
    Contact,
    Organization,
    OrganizationInvite,
    OrganizationStatus,
    PrimarySector,
    TeamSizeRange,
)
from commcare_connect.solicitation.forms import SEARCHABLE_SELECT
from commcare_connect.users.models import User
from commcare_connect.utils.forms import ManagedOptionForm
from commcare_connect.utils.permission_const import ORG_MANAGEMENT_SETTINGS_ACCESS

EARLIEST_ESTABLISHMENT_YEAR = 1800


class OrganizationProfileForm(forms.ModelForm):
    """Collects an organization's profile as the create wizard's steps.

    Subclasses reuse the fields and validation and supply their own layout via `_layout`.
    """

    class Meta:
        model = Organization
        fields = (
            "name",
            "short_name",
            "has_used_connect",
            "year_of_establishment",
            "team_size",
            "flws_managed",
            "countries",
            "regions",
            "primary_sectors",
            "website",
            "office_address",
            "contact_emails",
            "eoi_links",
            "notes",
        )
        widgets = {
            "year_of_establishment": forms.Select(
                attrs={"data-tomselect": "1", "placeholder": gettext_lazy("Select year")}
            ),
            "countries": forms.SelectMultiple(
                attrs={"data-tomselect": "1", "placeholder": gettext_lazy("Select countries")}
            ),
            "primary_sectors": forms.SelectMultiple(
                attrs={"data-tomselect": "1", "placeholder": gettext_lazy("Select primary sectors")}
            ),
            "regions": forms.Textarea(attrs={"rows": 3}),
            "office_address": forms.Textarea(attrs={"rows": 3}),
            "contact_emails": forms.Textarea(attrs={"rows": 3}),
            "eoi_links": forms.Textarea(attrs={"rows": 3}),
            "notes": forms.Textarea(attrs={"rows": 4}),
        }
        labels = {
            "name": gettext_lazy("Organization Name"),
            "short_name": gettext_lazy("Short Name"),
            "has_used_connect": gettext_lazy("Has Used Connect Before?"),
            "year_of_establishment": gettext_lazy("Year of Establishment"),
            "team_size": gettext_lazy("Team Size"),
            "flws_managed": gettext_lazy("Number of FLW's Managed"),
            "primary_sectors": gettext_lazy("Primary Sectors"),
            "office_address": gettext_lazy("Office Address"),
            "contact_emails": gettext_lazy("Contact Emails"),
            "eoi_links": gettext_lazy("EOI Links"),
        }
        help_texts = {
            "name": gettext_lazy(
                "This would be used to create the Organization URL, "
                "and you will not be able to change the URL in future."
            ),
            # The separators named here are set in static/js/organization_profile.js.
            "contact_emails": gettext_lazy("Press comma, space or Enter after each email address."),
            "eoi_links": gettext_lazy("Expression of Interest (EOI) links. Press space or Enter after each one."),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["team_size"].choices = [("", gettext("Select team size")), *TeamSizeRange.choices]
        self.fields["year_of_establishment"].widget.choices = _year_choices()
        self._drop_unpermitted_fields()
        self.helper = helper.FormHelper(self)
        self.helper.form_tag = False
        self.helper.disable_csrf = True
        self.helper.layout = self._layout()

    def _drop_unpermitted_fields(self):
        """Hook: remove fields the user may not edit, before the layout names them."""

    def _layout(self):
        return layout.Layout(
            _wizard_step(
                1,
                gettext("Organization"),
                "name",
                "short_name",
                layout.Field(
                    "has_used_connect",
                    wrapper_class="flex items-center gap-4 [&>label]:mb-0",
                ),
                "year_of_establishment",
                "website",
            ),
            _wizard_step(
                2,
                gettext("Operations"),
                "team_size",
                "flws_managed",
                "countries",
                "regions",
                "primary_sectors",
            ),
            _wizard_step(
                3,
                gettext("Contact & documents"),
                "office_address",
                "contact_emails",
                "eoi_links",
                "notes",
                *self._final_step_extras(),
            ),
        )

    def _final_step_extras(self):
        """Hook: layout items to show after the profile fields, beside the submit button."""
        return ()

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        # Organizations that already share a name must stay editable; only a new or changed name is checked.
        if "name" not in self.changed_data:
            return name
        duplicates = Organization.objects.filter(name__iexact=name)
        if self.instance.pk:
            duplicates = duplicates.exclude(pk=self.instance.pk)
        if duplicates.exists():
            raise ValidationError(gettext("An organization with this name already exists."))
        return name

    def clean_contact_emails(self):
        return _clean_lines(
            self.cleaned_data.get("contact_emails", ""),
            EmailValidator(),
            gettext("Invalid email(s): %(bad)s"),
        )

    def clean_eoi_links(self):
        return _clean_lines(
            self.cleaned_data.get("eoi_links", ""),
            URLValidator(),
            gettext("Invalid URL(s): %(bad)s"),
        )

    def clean_year_of_establishment(self):
        return validate_year_of_establishment(self.cleaned_data.get("year_of_establishment"))


EXISTING_ORGANIZATION_HELP_TEXTS = OrganizationProfileForm.Meta.help_texts | {
    "name": gettext_lazy("Renaming the organization does not change its URL."),
}


class OrganizationCreateForm(OrganizationProfileForm):
    """Creates an organization from the create wizard.

    Only ORG_MANAGEMENT_SETTINGS_ACCESS holders may skip joining it: that permission still lets them
    edit its profile, whereas anyone else would be locked out of the organization they just made.
    """

    skip_membership = forms.BooleanField(
        required=False,
        label=gettext_lazy("Create without becoming a member"),
        help_text=gettext_lazy("You can still edit its profile, but not its members or opportunities."),
    )

    def __init__(self, *args, **kwargs):
        self.user = kwargs.pop("user")
        super().__init__(*args, **kwargs)

    def _drop_unpermitted_fields(self):
        if not self.user.has_perm(ORG_MANAGEMENT_SETTINGS_ACCESS):
            del self.fields["skip_membership"]

    def _final_step_extras(self):
        if "skip_membership" in self.fields:
            return (_toggle("skip_membership"),)
        return ()


class OrganizationChangeForm(OrganizationProfileForm):
    """Edits an existing organization's profile from Organization Home."""

    class Meta(OrganizationProfileForm.Meta):
        fields = OrganizationProfileForm.Meta.fields + ("program_manager",)
        labels = OrganizationProfileForm.Meta.labels | {
            "program_manager": gettext_lazy("Enable Program Manager"),
        }
        help_texts = EXISTING_ORGANIZATION_HELP_TEXTS

    def __init__(self, *args, **kwargs):
        self.user = kwargs.pop("user")
        super().__init__(*args, **kwargs)

    def _drop_unpermitted_fields(self):
        if not self.user.has_perm(ORG_MANAGEMENT_SETTINGS_ACCESS):
            del self.fields["program_manager"]

    def _layout(self):
        return layout.Layout(
            _section(
                gettext("Organization"),
                "name",
                "short_name",
                "year_of_establishment",
                "website",
                *self._toggles(),
            ),
            _section(
                gettext("Operations"),
                "team_size",
                "flws_managed",
                "countries",
                "primary_sectors",
                _full_width("regions"),
            ),
            _section(
                gettext("Contact & documents"),
                "office_address",
                "contact_emails",
                "eoi_links",
                "notes",
            ),
            layout.Div(
                layout.Submit("submit", gettext("Update"), css_class="button button-md primary-dark"),
                css_class="flex justify-end",
            ),
        )

    def _toggles(self):
        """Pairs the two switches in one row, or spans the lone one when the user can't set both."""
        if "program_manager" in self.fields:
            return [_toggle("has_used_connect"), _toggle("program_manager")]
        return [_full_width(_toggle("has_used_connect"))]


class OrganizationDirectoryForm(OrganizationProfileForm):
    """Organization profile form requiring countries, regions and sectors, with status and agreement links."""

    REQUIRED_FIELDS = ("name", "short_name", "countries", "regions", "primary_sectors")

    class Meta(OrganizationProfileForm.Meta):
        fields = (
            "name",
            "short_name",
            "status",
            "year_of_establishment",
            "has_used_connect",
            "team_size",
            "flws_managed",
            "countries",
            "regions",
            "primary_sectors",
            "website",
            "office_address",
            "contact_emails",
            "eoi_links",
            "latest_msa_link",
            "latest_work_order_link",
            "notes",
            "is_test",
        )
        widgets = OrganizationProfileForm.Meta.widgets | {
            "has_used_connect": forms.Select(choices=((True, gettext_lazy("Yes")), (False, gettext_lazy("No")))),
            "is_test": forms.Select(choices=((False, gettext_lazy("No")), (True, gettext_lazy("Yes")))),
            "regions": forms.TextInput(),
            "office_address": forms.TextInput(),
        }
        labels = OrganizationProfileForm.Meta.labels | {
            "has_used_connect": gettext_lazy("Has Used Connect"),
            "team_size": gettext_lazy("Org Team Size"),
            "flws_managed": gettext_lazy("No. of FLWs Managed"),
            "countries": gettext_lazy("Countries of Operation"),
            "regions": gettext_lazy("Regions / States of Operation"),
            "primary_sectors": gettext_lazy("Primary Sector(s)"),
            "contact_emails": gettext_lazy("Email Addresses"),
            "latest_msa_link": gettext_lazy("Latest MSA Link"),
            "latest_work_order_link": gettext_lazy("Latest Work Order Link"),
            "notes": gettext_lazy("Organization Notes"),
            "is_test": gettext_lazy("Test Organization?"),
        }
        help_texts = EXISTING_ORGANIZATION_HELP_TEXTS

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.REQUIRED_FIELDS:
            self.fields[field].required = True
        self.fields["status"].choices = [("", "—"), *OrganizationStatus.choices]
        self.fields["status"].label = value_with_icon_tooltip(
            self.fields["status"].label,
            render_to_string(
                "organization/directory/status_definitions.html",
                {"definitions": ORGANIZATION_STATUS_DEFINITIONS.items()},
            ),
        )

    def _layout(self):
        return layout.Layout(
            layout.Div(
                _full_width("name"),
                "short_name",
                "status",
                "year_of_establishment",
                "has_used_connect",
                "team_size",
                "flws_managed",
                "is_test",
                _full_width("countries"),
                _full_width("regions"),
                _full_width("primary_sectors"),
                "website",
                "office_address",
                _full_width("contact_emails"),
                _full_width("eoi_links"),
                "latest_msa_link",
                "latest_work_order_link",
                _full_width("notes"),
                css_class="grid grid-cols-1 sm:grid-cols-2 gap-x-6 gap-y-1",
            ),
        )


class ContactForm(forms.ModelForm):
    class Meta:
        model = Contact
        fields = ("name", "organization", "title", "is_main_poc", "email", "phone", "notes")
        widgets = {
            "organization": forms.Select(
                attrs={
                    "data-tomselect": "1",
                    "data-tomselect:no-remove-button": "1",
                    "placeholder": gettext_lazy("Select organization"),
                }
            ),
            "is_main_poc": forms.Select(choices=((False, gettext_lazy("No")), (True, gettext_lazy("Yes")))),
            "notes": forms.Textarea(attrs={"rows": 3}),
        }
        labels = {
            "name": gettext_lazy("Contact Full Name"),
            "organization": gettext_lazy("Organization Name"),
            "title": gettext_lazy("Role / Title"),
            "is_main_poc": gettext_lazy("Main Point of Contact?"),
            "email": gettext_lazy("Email Address"),
            "phone": gettext_lazy("Phone Number"),
            "notes": gettext_lazy("Contact Notes"),
        }
        help_texts = {
            "organization": gettext_lazy("Links this contact to an existing Organization."),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["organization"].queryset = Organization.objects.order_by("name")
        self.fields["organization"].empty_label = gettext("Select organization")
        self.helper = helper.FormHelper(self)
        self.helper.form_tag = False
        self.helper.disable_csrf = True
        self.helper.layout = layout.Layout(
            layout.Div(
                _full_width("name"),
                _full_width("organization"),
                "title",
                layout.Div(
                    "is_main_poc",
                    layout.HTML('{% include "organization/directory/poc_change_warning_slot.html" %}'),
                ),
                "email",
                "phone",
                _full_width("notes"),
                css_class="grid grid-cols-1 sm:grid-cols-2 gap-x-6 gap-y-1",
            ),
        )

    def clean_email(self):
        email = self.cleaned_data["email"].strip()
        existing = (
            Contact.objects.filter(email__iexact=email).exclude(pk=self.instance.pk).select_related("organization")
        )
        if contact := existing.first():
            if contact.is_archived:
                message = gettext("This email already belongs to %(name)s (archived) at %(organization)s.")
            else:
                message = gettext("This email already belongs to %(name)s at %(organization)s.")
            raise ValidationError(message, params={"name": contact.name, "organization": contact.organization.name})
        return email

    def _get_validation_exclusions(self):
        # Contact.save() unmarks the organization's other main contact first, so the one-main-contact
        # constraint can't be broken by this form and must not reject a new main contact.
        return super()._get_validation_exclusions() | {"is_main_poc"}


def _wizard_step(number, title, *fields):
    """Wraps a field group as one wizard step.

    `organizationWizard` shows one step at a time and lifts `data-step-title` into the step
    indicator, so the title is named once here rather than repeated as a heading in the form.
    """
    return layout.Div(
        layout.Fieldset("", *fields, aria_label=title),
        css_class="wizard-step",
        data_step_title=title,
        x_show=f"step === {number}",
        x_cloak=True,
    )


def _section(title, *fields):
    return layout.Div(
        layout.Fieldset(
            title,
            layout.Div(*fields, css_class="grid grid-cols-1 sm:grid-cols-2 gap-x-6 gap-y-1"),
        ),
        css_class="card_bg mb-6 form_section",
    )


def _toggle(field):
    """Renders a boolean as a labelled row rather than a bare checkbox beside its label.

    Help text wraps onto its own line beneath, so it doesn't push the switch off the row's edge.
    """
    return layout.Field(
        field,
        css_class=CHECKBOX_CLASS,
        wrapper_class=(
            "bg-slate-100 flex flex-wrap items-center justify-between p-4 rounded-lg "
            "[&>label]:mb-0 [&>small]:basis-full [&>small]:mt-1"
        ),
    )


def _full_width(field):
    """Spans a field across both columns — for the ones a half-width control would cramp."""
    return layout.Div(field, css_class="sm:col-span-2")


def _year_choices():
    """Newest first: a recently founded organization is the likelier pick."""
    years = range(timezone.now().year, EARLIEST_ESTABLISHMENT_YEAR - 1, -1)
    return [("", gettext("Select year")), *((year, year) for year in years)]


def validate_year_of_establishment(year):
    """Bounds the year against the calendar at call time, so the ceiling moves without a migration."""
    if year is None:
        return year
    current = timezone.now().year
    if year < EARLIEST_ESTABLISHMENT_YEAR or year > current:
        raise ValidationError(
            gettext("Year must be between %(earliest)s and %(current)s."),
            params={"earliest": EARLIEST_ESTABLISHMENT_YEAR, "current": current},
        )
    return year


def _clean_lines(raw, validator, error_message):
    """Validates one entry per line, returning them normalized back into a newline-separated string."""
    entries = [line.strip() for line in raw.splitlines() if line.strip()]
    bad = []
    for entry in entries:
        try:
            validator(entry)
        except ValidationError:
            bad.append(entry)
    if bad:
        raise ValidationError(error_message, params={"bad": ", ".join(bad)})
    return "\n".join(entries)


class SolicitationOrganizationForm(forms.Form):
    """Picks the program manager organization a new solicitation is to be posted under."""

    organization = forms.ModelChoiceField(
        label=gettext_lazy("Organization"),
        queryset=Organization.objects.filter(program_manager=True).order_by("name"),
        empty_label=gettext_lazy("Select an organization"),
        widget=SEARCHABLE_SELECT,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Organization.__str__ is its slug; staff pick organizations by name.
        self.fields["organization"].label_from_instance = attrgetter("name")
        self.helper = helper.FormHelper()
        self.helper.form_tag = False


class PrimarySectorForm(ManagedOptionForm):
    locked_slug_help_text = gettext_lazy("Data exports identify primary sectors by it, so it can't change.")

    class Meta(ManagedOptionForm.Meta):
        model = PrimarySector


class OrganizationInviteForm(forms.ModelForm):
    email = forms.EmailField(
        max_length=254,
        required=True,
        label="",
        widget=forms.TextInput(attrs={"placeholder": "Enter email address"}),
    )

    class Meta:
        model = OrganizationInvite
        fields = ("email", "role")
        labels = {"role": ""}

    def __init__(self, *args, **kwargs):
        self.organization = kwargs.pop("organization")
        super().__init__(*args, **kwargs)

        self.helper = helper.FormHelper(self)
        self.helper.form_tag = False
        self.helper.layout = layout.Layout(
            layout.Row(
                layout.Field("email", wrapper_class="col-md-5"),
                layout.Field("role", wrapper_class="col-md-5"),
                layout.Div(
                    layout.Submit("submit", gettext("Submit"), css_class="button button-md primary-dark float-end")
                ),
                css_class="flex flex-col",
            ),
        )

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()

        if User.objects.filter(email__iexact=email, memberships__organization=self.organization).exists():
            raise ValidationError(gettext("This person is already a member of this organization."))

        existing = OrganizationInvite.objects.filter(organization=self.organization, email=email).first()
        if existing and existing.is_in_reinvite_cooldown:
            raise ValidationError(gettext("An invite was just sent to this address. Try again in a few minutes."))

        return email


class InviteAcceptForm(SetPasswordForm):
    """Sets a password for a brand-new user accepting an organization invite."""

    agree = forms.BooleanField(
        required=True,
        label=gettext_lazy("I agree to the Acceptable Use Policy"),
        error_messages={"required": gettext_lazy("You must agree to the Acceptable Use Policy to continue.")},
    )


class AddCredentialForm(forms.Form):
    credential = forms.CharField(widget=forms.Select)
    users = forms.CharField(
        widget=forms.Textarea(
            attrs=dict(
                placeholder="Enter the phone numbers of the users you want to add the "
                "credential to, one on each line.",
            )
        ),
    )

    def __init__(self, *args, **kwargs):
        credentials = kwargs.pop("credentials", [])
        super().__init__(*args, **kwargs)

        self.fields["credential"].widget.choices = [(c.name, c.name) for c in credentials]

        self.helper = helper.FormHelper(self)
        self.helper.layout = layout.Layout(
            layout.Row(
                layout.Field("credential"),
                layout.Field("users"),
                layout.Div(
                    layout.Submit("submit", gettext("Submit"), css_class="button button-md primary-dark float-end")
                ),
                css_class="flex flex-col",
            ),
        )

    def clean_users(self):
        user_data = self.cleaned_data["users"]
        split_users = [line.strip() for line in user_data.splitlines() if line.strip()]
        return split_users


class ContactPocChangeForm(forms.Form):
    """Reads a contact form's point of contact fields to find the main point of contact they would replace."""

    organization = forms.IntegerField()
    is_main_poc = forms.BooleanField(required=False)
    contact = forms.UUIDField(required=False)
    name = forms.CharField(required=False)

    def main_poc_to_replace(self):
        if not self.is_valid() or not self.cleaned_data["is_main_poc"]:
            return None
        return (
            Contact.objects.filter(organization_id=self.cleaned_data["organization"], is_main_poc=True)
            .exclude(contact_id=self.cleaned_data["contact"])
            .select_related("organization")
            .first()
        )
