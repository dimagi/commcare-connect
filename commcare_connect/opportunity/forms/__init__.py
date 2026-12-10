import datetime
import json
import logging
from functools import cached_property
from urllib.parse import urlencode

from crispy_forms.helper import FormHelper
from crispy_forms.layout import HTML, Column, Div, Field, Fieldset, Layout, Row, Submit
from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Count, F, Max, Min, Sum, TextChoices
from django.urls import reverse
from django.utils.formats import date_format
from django.utils.html import format_html
from django.utils.timezone import now
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _
from jsonpath_ng.exceptions import JSONPathError
from waffle import switch_is_active

from commcare_connect.commcarehq.const import (
    APP_DOMAIN_PLACEHOLDER_CHOICE,
    APP_PLACEHOLDER_CHOICE,
    DOMAIN_PLACEHOLDER_CHOICE,
)
from commcare_connect.flags.switch_names import (
    AUTOMATIC_VISIT_VERIFICATION,
    ENABLE_PROGRAM_ACCESS_REDESIGN,
    OPPORTUNITY_CREDENTIALS,
    OPTIONAL_DAILY_LIMIT,
)
from commcare_connect.opportunity.models import (
    AudioAttachment,
    BilledEntity,
    CommCareApp,
    Country,
    CredentialConfiguration,
    Currency,
    DeliverUnit,
    DeliverUnitFlagRules,
    DeliveryType,
    FormJsonValidationRules,
    HQApiKey,
    Opportunity,
    OpportunityAccess,
    OpportunityClaim,
    OpportunityClaimLimit,
    OpportunityVerificationFlags,
    PaymentUnit,
    UserVisit,
    VisitReviewStatus,
    VisitValidationStatus,
)
from commcare_connect.opportunity.models.verification import parse_question_path
from commcare_connect.organization.models import Organization
from commcare_connect.program.helpers import eligible_supervising_organizations
from commcare_connect.program.models import ProgramApplicationStatus
from commcare_connect.program.utils import is_opportunity_pm, program_access_level_from_request
from commcare_connect.users.models import User, UserCredential
from commcare_connect.utils.commcarehq_api import (
    CommCareHQAccessDenied,
    app_path,
    check_api_key_access,
    is_valid_hq_domain_name,
    mobile_workers_path,
)
from commcare_connect.utils.forms import DATE_INPUT, ManagedOptionForm

logger = logging.getLogger(__name__)

FILTER_COUNTRIES = [("+276", "Malawi"), ("+234", "Nigeria"), ("+27", "South Africa"), ("+91", "India")]

CHECKBOX_CLASS = "simple-toggle"

API_KEY_PLACEHOLDER_CHOICE = ("", "Select a HQ Server to load API Keys.")
# The fields a learn-less opportunity doesn't ask for.
LEARN_APP_FIELDS = ("learn_app_domain", "learn_app", "learn_app_description", "learn_app_passing_score")
USES_LEARN_APP_FIELD = "uses_learn_app"
API_KEY_FIELD_TEMPLATE = "opportunity/partials/api_key_field.html"


class HQApiKeyCreateForm(forms.ModelForm):
    def __init__(self, *args, fixed_hq_server=None, **kwargs):
        """`fixed_hq_server` pins the key to that server, for pages whose key select only lists that server's
        keys. The server select is then disabled."""
        super().__init__(*args, **kwargs)
        self.fixed_hq_server = fixed_hq_server
        if fixed_hq_server:
            # A disabled field ignores the posted value and uses its initial one, so no other server gets through.
            self.fields["hq_server"].initial = fixed_hq_server.pk
            self.fields["hq_server"].disabled = True

        self.helper = FormHelper(self)
        self.helper.layout = Layout(
            Field("hq_server"),
            Field("api_key"),
            Div(Submit("submit", "Save", css_class="button button-md primary-dark"), css_class="flex justify-end"),
        )
        self.helper.form_tag = False

    class Meta:
        model = HQApiKey
        fields = ("hq_server", "api_key")

    def clean_api_key(self):
        # The key is sent in an HTTP header, which can only carry ASCII. A paste can bring along an invisible
        # character, such as a zero-width space, that would make every request with the key fail.
        api_key = self.cleaned_data["api_key"]
        if not api_key.isascii():
            raise forms.ValidationError(
                _("The API key has a character that isn't in CommCare HQ API keys. Copy it from HQ again.")
            )
        return api_key


class OpportunityUserInviteForm(forms.Form):
    def __init__(self, *args, **kwargs):
        self.opportunity = kwargs.pop("opportunity", None)
        super().__init__(*args, **kwargs)

        self.helper = FormHelper(self)
        self.helper.layout = Layout(
            Field("users"),
            Submit("submit", "Submit", css_id="send-invites", css_class="button button-md primary-dark float-end"),
        )
        self.fields["users"] = forms.CharField(
            widget=forms.Textarea,
            required=True,
            help_text=_(
                "Enter the phone numbers of the users you want to add to this opportunity with the"
                " country code. Press Enter or comma after each one."
            ),
        )

    def _validate_and_parse_users(self, user_data):
        if not user_data:
            return []

        if self.opportunity and not self.opportunity.is_setup_complete:
            raise ValidationError(gettext("Please finish setting up the opportunity before inviting users."))

        user_numbers = [line.strip() for line in user_data.splitlines() if line.strip()]
        for user_number in user_numbers:
            if not user_number.startswith("+") or not user_number[1:].isdigit():
                raise ValidationError(
                    gettext("Phone numbers must contain only digits and include the country code starting with '+'")
                )

        return user_numbers

    def clean_users(self):
        user_data = self.cleaned_data["users"]
        if user_data and self.opportunity and self.opportunity.has_ended:
            raise ValidationError(gettext("This opportunity has ended. You cannot invite more workers."))
        return self._validate_and_parse_users(user_data)


class OpportunityChangeForm(OpportunityUserInviteForm, forms.ModelForm):
    currency = forms.ModelChoiceField(
        label=_("Currency"),
        queryset=Currency.objects.order_by("code"),
        widget=forms.Select(attrs={"data-tomselect": "1"}),
        empty_label=_("Select a currency"),
    )
    country = forms.ModelChoiceField(
        label=_("Country"),
        queryset=Country.objects.order_by("name"),
        widget=forms.Select(attrs={"data-tomselect": "1"}),
        empty_label=_("Select a country"),
    )
    end_date = forms.DateField(
        widget=DATE_INPUT,
        required=False,
        help_text=_("Extends opportunity end date for all users."),
    )

    class Meta:
        model = Opportunity
        fields = [
            "name",
            "description",
            "active",
            "currency",
            "country",
            "short_description",
            "is_test",
            "delivery_type",
        ]

    def __init__(self, *args, **kwargs):
        self.latest_active_history_event = kwargs.pop("latest_active_history_event", None)
        self.request = kwargs.pop("request", None)
        super().__init__(*args, **kwargs)
        self.opportunity = self.instance
        if self._can_edit_supervising_organization():
            self._add_supervising_organization_field()
        if self._can_replace_api_key():
            self._add_api_key_field()

        self.fields["users"].required = False
        layout_fields = [
            Row(
                HTML(
                    f"""
                    <div class='col-span-2'>
                        <h6 class='title-sm'>{_("Opportunity Details")}</h6>
                        <span class='hint'>{_("Edit the details of the opportunity. All fields are mandatory.")}</span>
                    </div>
                """
                ),
                Column(
                    Field("name", wrapper_class="w-full"),
                    Field("short_description", wrapper_class="w-full"),
                    Field("description", wrapper_class="w-full"),
                    *(
                        [Field("supervising_organization", wrapper_class="w-full")]
                        if "supervising_organization" in self.fields
                        else []
                    ),
                ),
                Column(
                    Field("delivery_type"),
                    Field(
                        "active",
                        css_class=CHECKBOX_CLASS,
                        wrapper_class="bg-slate-100 flex items-center justify-between p-4 rounded-lg",
                    ),
                    HTML(
                        "{% load i18n %}"
                        "{% with latest_active_event=form.latest_active_history_event %}"
                        '{% include "opportunity/partials/active_toggle_metadata.html" %}'
                        "{% endwith %}"
                    ),
                    Field(
                        "is_test",
                        css_class=CHECKBOX_CLASS,
                        wrapper_class="bg-slate-100 flex items-center justify-between p-4 rounded-lg",
                    ),
                ),
                css_class="grid grid-cols-2 gap-4 p-6 card_bg",
            ),
            Row(
                HTML(
                    f"""
                    <div class='col-span-2'>
                        <h6 class='title-sm'>{_("Date")}</h6>
                        <span class='hint'>
                            {
                        _(
                            "Optional: If not specified, the opportunity start & "
                            "end dates will apply to the form submissions."
                        )
                    }
                        </span>
                    </div>
                """
                ),
                Column(
                    Field("end_date"),
                ),
                Column(Field("currency")),
                Column(Field("country")),
                css_class="grid grid-cols-2 gap-4 p-6 card_bg",
            ),
            *([self._api_key_layout()] if "api_key" in self.fields else []),
            Row(
                HTML(f"<div class='col-span-2'><h6 class='title-sm'>{_('Invite Connect Workers')}</h6></div>"),
                Row(Field("users", wrapper_class="w-full"), css_class="col-span-2"),
                css_class="grid grid-cols-2 gap-4 p-6 card_bg",
            ),
        ]

        if switch_is_active(OPPORTUNITY_CREDENTIALS):
            _cred_config = (
                CredentialConfiguration.objects.filter(opportunity=self.instance).first() if self.instance else None
            )
            layout_fields.append(
                Row(
                    HTML(
                        format_html(
                            """
                            <div class='col-span-2'>
                                <div class='flex items-center gap-3 mb-1'>
                                    <h6 class='title-sm'>{heading}</h6>
                                    <input type='checkbox' name='enable_credentials'
                                           class='simple-toggle' x-model='credentialsEnabled'>
                                </div>
                                <span class='hint'>
                                    {hint}
                                </span>
                            </div>
                            """,
                            heading=_("Manage Credentials"),
                            hint=format_html(
                                _(
                                    "Configure credential requirements for learning and delivery."
                                    " Disabling this section means no credential requirements will"
                                    " be set for the opportunity. For more information,"
                                    " please refer to the {link_start}following documentation{link_end}."
                                ),
                                link_start=format_html(
                                    '<a href="{}" target="_blank" class="text-blue-600 hover:underline">',
                                    "https://dimagi.atlassian.net/wiki/spaces/connectpublic/"
                                    "pages/3383132164/Managing+Credentials",
                                ),
                                link_end=format_html("</a>"),
                            ),
                        )
                    ),
                    *self._learn_level_columns(),
                    Column(
                        Field("delivery_level"),
                        **{"x-show": "credentialsEnabled"},
                    ),
                    css_class="grid grid-cols-2 gap-4 p-6 card_bg",
                    **{"x-data": f"{{ credentialsEnabled: {'true' if _cred_config else 'false'} }}"},
                )
            )
            self.add_credential_fields(_cred_config)

        layout_fields.append(
            Row(Submit("submit", "Submit", css_class="button button-md primary-dark"), css_class="flex justify-end")
        )

        self.helper = FormHelper(self)
        self.helper.layout = Layout(*layout_fields)
        self.fields["delivery_type"].disabled = True
        self.fields["currency"].disabled = True
        self.fields["country"].disabled = True

        if self.instance:
            if self.instance.end_date:
                self.initial["end_date"] = self.instance.end_date
            self.currently_active = self.instance.active
        if self.instance.pk:
            self._set_end_date_limits()

    def _set_end_date_limits(self):
        _first_unit_date, last_unit_date = payment_unit_date_bounds(self.instance)
        today = now().date()
        set_date_limits(
            field=self.fields["end_date"],
            earliest=max(today, last_unit_date or today),
            saved=self.instance.end_date,
        )
        if last_unit_date:
            end_help_text = cover_units_help_text(on_or_after=last_unit_date)
            self.fields["end_date"].help_text = f"{self.fields['end_date'].help_text} {end_help_text}"

    def _learn_level_columns(self):
        # Learn-less opportunities have no learning to credential.
        if not self.instance.learn_app_id:
            return []
        return [Column(Field("learn_level"), **{"x-show": "credentialsEnabled"})]

    def add_credential_fields(self, credential_config=None):
        self.fields["enable_credentials"] = forms.BooleanField(
            required=False,
            initial=credential_config is not None,
        )
        if self.instance.learn_app_id:
            self.fields["learn_level"] = forms.ChoiceField(
                choices=[("", _("None"))] + UserCredential.LearnLevel.choices,
                required=False,
                label=_("Learn Level"),
                help_text=_("Credential level required for completing the learning phase."),
                initial=credential_config.learn_level if credential_config else "",
            )
        self.fields["delivery_level"] = forms.ChoiceField(
            choices=[("", _("None"))] + UserCredential.DeliveryLevel.choices,
            required=False,
            label=_("Delivery Level"),
            help_text=_("Credential level required for completing deliveries."),
            initial=credential_config.delivery_level if credential_config else "",
        )

    def clean(self):
        cleaned_data = super().clean()
        _verify_api_key_access(self, cleaned_data.get("api_key"), _stored_apps(self.instance))
        end_date = cleaned_data.get("end_date")
        if end_date and "end_date" in self.changed_data:
            self._validate_end_date(end_date)
        if cleaned_data.get("users") and self._stays_ended(end_date):
            self.add_error("users", gettext("This opportunity has ended. You cannot invite more workers."))
        return cleaned_data

    def _validate_end_date(self, end_date):
        if end_date < now().date():
            self.add_error("end_date", gettext("End date can't be in the past."))
            return
        if end_date <= self.instance.start_date:
            self.add_error("end_date", gettext("End date must be after start date"))
            return
        try:
            validate_payment_unit_end_date(self.instance, end_date)
        except ValidationError as e:
            self.add_error(None, e)

    def _stays_ended(self, end_date):
        if not self.opportunity.has_ended:
            return False
        return not end_date or end_date < now().date()

    def clean_users(self):
        # Overrides the invite form's check for an ended opportunity, which clean() does with the new end date
        return self._validate_and_parse_users(self.cleaned_data.get("users"))

    def _can_edit_supervising_organization(self):
        """Only an org with PM-level oversight may reassign it.

        This form is reachable by any member of the opportunity's own organization, so
        without this check the delivering Network Manager could reassign oversight of its
        own opportunity and remove the program manager. `is_opportunity_pm` excludes that
        organization by definition, which is exactly the distinction needed here.
        """
        if self.request is None or not switch_is_active(ENABLE_PROGRAM_ACCESS_REDESIGN):
            return False
        if not self.instance.pk:
            return False
        return is_opportunity_pm(self.request, self.instance)

    def _add_supervising_organization_field(self):
        self.fields["supervising_organization"] = forms.ModelChoiceField(
            queryset=eligible_supervising_organizations(self.instance.program),
            required=True,
            initial=self.instance.supervising_organization,
            widget=forms.Select(attrs={"data-tomselect": "1"}),
            label=_("Supervising Organization"),
        )

    def clean_active(self):
        active = self.cleaned_data["active"]
        if active and not self.currently_active and self.instance.shares_app_with_active_opportunity():
            raise ValidationError("Cannot reactivate opportunity with reused applications", code="app_reused")
        return active

    def _can_replace_api_key(self):
        """Program admins, who also manage the key on the opportunity setup page, may replace it once the
        opportunity has the HQ server and apps it checks."""
        if self.request is None or not self.instance.pk:
            return False
        if not (self.instance.hq_server_id and self.instance.deliver_app_id):
            return False
        return program_access_level_from_request(self.request, self.instance.program).has_admin

    def _add_api_key_field(self):
        self.fields["api_key"] = forms.Field(
            label=_("API Key"),
            # Help text is not compiled as a template, unlike crispy HTML(), so the server name is only escaped.
            help_text=format_html(
                _("Connect uses this key to reach the opportunity's apps on {}."), self.instance.hq_server.name
            ),
            # Blank keeps the current key, so saving other edits never hinges on this select.
            required=False,
            initial=self.instance.api_key_id,
            widget=forms.Select(
                choices=fixed_server_api_key_choices(self.instance, self.request.user),
                attrs=_fixed_server_api_key_attrs(self.instance, self.request.org.slug),
            ),
        )

    def _api_key_layout(self):
        return Row(
            HTML('{% include "opportunity/partials/api_key_section_header.html" %}'),
            Field("api_key", template=API_KEY_FIELD_TEMPLATE),
            css_class="grid grid-cols-2 gap-4 p-6 card_bg",
        )

    def clean_api_key(self):
        if not self.cleaned_data["api_key"]:
            return self.instance.api_key
        return _allowed_api_key(
            self.cleaned_data["api_key"],
            user=self.request.user,
            hq_server=self.instance.hq_server,
            opportunity=self.instance,
        )

    def save(self, commit=True):
        # Attached at runtime, so absent from Meta.fields and skipped by construct_instance.
        if "supervising_organization" in self.cleaned_data:
            self.instance.supervising_organization = self.cleaned_data["supervising_organization"]
        if "api_key" in self.cleaned_data:
            self.instance.api_key = self.cleaned_data["api_key"]
        instance = super().save(commit=commit)
        if not switch_is_active(OPPORTUNITY_CREDENTIALS):
            return instance

        if not self.cleaned_data.get("enable_credentials"):
            CredentialConfiguration.objects.filter(opportunity=instance).delete()
            return instance

        learn_level = self.cleaned_data.get("learn_level") or None
        delivery_level = self.cleaned_data.get("delivery_level") or None
        CredentialConfiguration.objects.update_or_create(
            opportunity=instance,
            defaults={
                "learn_level": learn_level,
                "delivery_level": delivery_level,
            },
        )
        return instance


class OpportunityInitForm(forms.ModelForm):
    app_hint_text = "Add required apps to the opportunity. All fields are mandatory."
    # The edit form sets these from its opportunity before calling this form's `__init__`.
    _has_existing_accesses = False
    _is_learn_less = False
    currency = forms.ModelChoiceField(
        label=_("Currency"),
        queryset=Currency.objects.order_by("code"),
        widget=forms.Select(attrs={"data-tomselect": "1"}),
        empty_label=_("Select a currency"),
    )
    country = forms.ModelChoiceField(
        label=_("Country"),
        queryset=Country.objects.order_by("name"),
        widget=forms.Select(attrs={"data-tomselect": "1"}),
        empty_label=_("Select a country"),
    )

    class Meta:
        model = Opportunity
        fields = [
            "name",
            "description",
            "short_description",
            "currency",
            "country",
            "hq_server",
        ]

    def __init__(self, *args, **kwargs):
        self.user = kwargs.pop("user", {})
        self.org_slug = kwargs.pop("org_slug", "")
        self.program = kwargs.pop("program", None)
        # Whether the learn_less_opportunities flag is on for the page's request (user, org or opportunity)
        self.learn_less_enabled = kwargs.pop("learn_less_enabled", False)
        super().__init__(*args, **kwargs)
        # An opportunity that is already learn-less keeps the toggle after the flag is turned off, so it stays
        # editable and can be given a Learn app.
        if self.learn_less_enabled or self._is_learn_less:
            self._add_uses_learn_app_field()

        self.fields["short_description"].label = format_html(
            "{} <i class='fa-solid fa-circle-info text-gray-400' x-tooltip.raw='{}'></i>",
            _("Short description"),
            _(
                "This field is used to provide a description to users on the mobile app. "
                "It is displayed when the user wants to view more information about the opportunity."
            ),
        )

        if switch_is_active(ENABLE_PROGRAM_ACCESS_REDESIGN):
            self._add_supervising_organization_field()

        self.helper = FormHelper(self)
        self.helper.layout = Layout(
            Row(
                HTML(
                    "<div class='col-span-2'>"
                    "<h6 class='title-sm'>Opportunity Details</h6>"
                    "<span class='hint'>Add the details of the opportunity. All fields are mandatory.</span>"
                    "</div>"
                ),
                Column(
                    Field("name"),
                    Field("short_description"),
                    Field("description"),
                    *([Field("supervising_organization")] if "supervising_organization" in self.fields else []),
                ),
                Column(
                    Field("currency"),
                    Field("country"),
                    Field("hq_server"),
                    Field("api_key", template=API_KEY_FIELD_TEMPLATE),
                ),
                css_class="grid grid-cols-2 gap-4 card_bg",
            ),
            Row(
                HTML(
                    "<div class='col-span-2'>"
                    "<h6 class='title-sm'>Apps</h6>"
                    f"<span class='hint'>{self._app_hint_text()}</span>"
                    "</div>"
                ),
                self._learn_app_column(),
                Column(
                    Field("deliver_app_domain"),
                    Field("deliver_app"),
                    data_loading_states=True,
                ),
                css_class="grid grid-cols-2 gap-4 card_bg my-4",
                **self._apps_row_attrs(),
            ),
            Row(Submit("submit", "Submit", css_class="button button-md primary-dark"), css_class="flex justify-end"),
        )

        self.fields["description"] = forms.CharField(widget=forms.Textarea(attrs={"rows": 3}))
        self.fields["description"].label = format_html(
            "{} <i class='fa-solid fa-circle-info text-gray-400' x-tooltip.raw='{}'></i>",
            _("Description"),
            _("This field is used to provide a description to users accessing the opportunity on the web."),
        )

        def get_htmx_swap_attrs(url_query: str, include: str, trigger: str):
            return {
                "hx-get": reverse(url_query),
                "hx-include": include,
                "hx-trigger": trigger,
                "hx-target": "this",
                "data-loading-disable": True,
            }

        def get_domain_select_attrs():
            # opportunity_setup_selects.js sends `load-options` when the Learn toggle is turned on, as the API
            # key may have been chosen (or set by the Edit page) before then.
            return get_htmx_swap_attrs(
                "commcarehq:get_domains",
                "#id_hq_server, #id_api_key",
                "change from:#id_api_key, load-options",
            )

        def get_app_select_attrs(app_type: str):
            domain_select_id = f"#id_{app_type}_app_domain"
            return get_htmx_swap_attrs(
                "commcarehq:get_applications_by_domain",
                f"#id_hq_server, {domain_select_id}, #id_api_key",
                f"change from:{domain_select_id}",
            )

        self.fields["learn_app_domain"] = forms.Field(
            widget=forms.Select(
                choices=[DOMAIN_PLACEHOLDER_CHOICE],
                attrs=get_domain_select_attrs(),
            ),
        )
        self.fields["learn_app"] = forms.Field(
            widget=forms.Select(choices=[APP_DOMAIN_PLACEHOLDER_CHOICE], attrs=get_app_select_attrs("learn"))
        )
        self.fields["learn_app_description"] = forms.CharField(widget=forms.Textarea(attrs={"rows": 3}))
        self.fields["learn_app_passing_score"] = forms.IntegerField(max_value=100, min_value=0)

        self.fields["deliver_app_domain"] = forms.Field(
            widget=forms.Select(
                choices=[DOMAIN_PLACEHOLDER_CHOICE],
                attrs=get_domain_select_attrs(),
            ),
        )
        self.fields["deliver_app"] = forms.Field(
            widget=forms.Select(choices=[APP_DOMAIN_PLACEHOLDER_CHOICE], attrs=get_app_select_attrs("deliver"))
        )

        self.fields["api_key"] = forms.Field(
            widget=forms.Select(
                choices=[API_KEY_PLACEHOLDER_CHOICE],
                attrs=get_htmx_swap_attrs(
                    "users:get_api_keys",
                    "#id_hq_server",
                    "change from:#id_hq_server, reload_api_keys from:body",
                ),
            ),
        )

        for field_name in ["currency", "country"]:
            form_field = self.fields[field_name]
            form_field.initial = getattr(self.program, field_name)
            form_field.widget.attrs.update({"readonly": "readonly", "disabled": True})
            form_field.required = False

        program_members = Organization.objects.filter(
            programapplication__program=self.program,
            programapplication__status=ProgramApplicationStatus.ACCEPTED,
        ).distinct()
        self.fields["organization"] = forms.ModelChoiceField(
            queryset=program_members,
            required=True,
            widget=forms.Select(attrs={"class": "form-control"}),
            label=_("Network Manager Organization"),
        )
        opportunity_details_row = self.helper.layout[0]
        opportunity_details_row.fields.insert(1, Column(Field("organization"), css_class="col-span-2"))

        if USES_LEARN_APP_FIELD in self.fields:
            # The toggle hides these fields, and a hidden input marked `required` stops the browser submitting.
            # `clean()` requires them when the toggle is on.
            for field_name in LEARN_APP_FIELDS:
                self.fields[field_name].required = False

    def uses_learn_app(self):
        """Whether the opportunity being set up has a Learn app: the toggle's posted value, or its initial value
        when the form is unbound or the toggle is disabled. Always true when the toggle isn't shown."""
        if USES_LEARN_APP_FIELD not in self.fields:
            return True
        return bool(self[USES_LEARN_APP_FIELD].value())

    def _app_hint_text(self):
        return self.app_hint_text

    def _add_uses_learn_app_field(self):
        self.fields[USES_LEARN_APP_FIELD] = forms.BooleanField(
            required=False,
            initial=not self._is_learn_less,
            label=_("This opportunity uses a Learn app"),
            # Disabled from the start: a disabled checkbox isn't posted, and until it is disabled its absence reads
            # as "off", which the layout and the required Learn fields would act on.
            disabled=self._has_existing_accesses,
        )

    def _apps_row_attrs(self):
        if USES_LEARN_APP_FIELD not in self.fields:
            return {}
        return {"x-data": f"{{ usesLearnApp: {'true' if self.uses_learn_app() else 'false'} }}"}

    def _learn_app_column(self):
        learn_fields = [Field(field_name) for field_name in LEARN_APP_FIELDS]
        if USES_LEARN_APP_FIELD not in self.fields:
            return Column(*learn_fields, data_loading_states=True)
        return Column(
            HTML('{% include "opportunity/partials/learn_app_toggle_label.html" %}'),
            Field(
                USES_LEARN_APP_FIELD,
                css_class=CHECKBOX_CLASS,
                wrapper_class="bg-slate-100 flex items-center justify-between p-4 rounded-lg",
                **{"x-model": "usesLearnApp"},
            ),
            Div(*learn_fields, **{"x-show": "usesLearnApp"}),
            data_loading_states=True,
        )

    def _add_supervising_organization_field(self):
        """The supervising organization oversees the work; it does not replace the
        delivering organization chosen in `organization`. Both roles can coexist on the
        same organization."""
        self.fields["supervising_organization"] = forms.ModelChoiceField(
            queryset=eligible_supervising_organizations(self.program),
            required=True,
            initial=self.program.organization,
            widget=forms.Select(attrs={"data-tomselect": "1"}),
            label=_("Supervising Organization"),
        )

    def clean_api_key(self):
        """Accept the opportunity's current key while its HQ server is unchanged, or one of the user's own keys
        on the selected HQ server."""
        return _allowed_api_key(
            self.cleaned_data["api_key"],
            user=self.user,
            hq_server=self.cleaned_data.get("hq_server"),
            opportunity=self.instance,
        )

    def clean_learn_app_domain(self):
        domain = self.cleaned_data["learn_app_domain"]
        if not self.uses_learn_app():
            return None
        if not domain and USES_LEARN_APP_FIELD in self.fields:
            return domain  # reported as missing by clean()
        return _clean_app_domain(domain)

    def clean_deliver_app_domain(self):
        return _clean_app_domain(self.cleaned_data["deliver_app_domain"])

    def clean(self):
        cleaned_data = super().clean()
        self._clean_learn_fields(cleaned_data)
        if cleaned_data:
            try:
                self._parse_app_choices(cleaned_data)
            except KeyError:
                raise forms.ValidationError("Invalid app data")
            if not self.errors:
                _verify_api_key_access(self, cleaned_data.get("api_key"), self._posted_apps())
            return cleaned_data

    def _clean_learn_fields(self, cleaned_data):
        """Require the Learn fields when the toggle is on. When it is off, the hidden Learn inputs still post
        whatever they held, and a learn-less opportunity ignores them."""
        if self.uses_learn_app():
            if USES_LEARN_APP_FIELD in self.fields:
                self._require_learn_fields(cleaned_data)
            return
        for field_name in LEARN_APP_FIELDS:
            self.errors.pop(field_name, None)
            cleaned_data[field_name] = None

    def _parse_app_choices(self, cleaned_data):
        """Decode the posted app choices, which the selects post as JSON. Raises KeyError when one is missing."""
        if self.uses_learn_app():
            cleaned_data["learn_app"] = json.loads(cleaned_data["learn_app"])
        cleaned_data["deliver_app"] = json.loads(cleaned_data["deliver_app"])
        learn_app = cleaned_data["learn_app"]
        if learn_app and learn_app["id"] == cleaned_data["deliver_app"]["id"]:
            self.add_error("learn_app", "Learn app and Deliver app cannot be same")
            self.add_error("deliver_app", "Learn app and Deliver app cannot be same")

    def _require_learn_fields(self, cleaned_data):
        for field_name in LEARN_APP_FIELDS:
            if field_name not in self.errors and cleaned_data.get(field_name) in (None, ""):
                self.add_error(field_name, self.fields[field_name].error_messages["required"])

    def _posted_apps(self):
        """The chosen apps as `(app_type, cc_domain, cc_app_id)`, the shape `_verify_api_key_access` takes."""
        return [
            (app_type, self.cleaned_data[f"{app_type}_app_domain"], self.cleaned_data[f"{app_type}_app"]["id"])
            for app_type in (("learn", "deliver") if self.uses_learn_app() else ("deliver",))
        ]

    def _build_commcare_app(self, *, app_type, organization, hq_server, created_by, update_existing=False):
        app_data = self.cleaned_data[f"{app_type}_app"]
        domain = self.cleaned_data[f"{app_type}_app_domain"]
        defaults = {
            "name": app_data["name"],
            "created_by": created_by,
            "modified_by": self.user.email,
        }
        if app_type == "learn":
            defaults.update(
                {
                    "description": self.cleaned_data["learn_app_description"],
                    "passing_score": self.cleaned_data["learn_app_passing_score"],
                }
            )
        app, created = CommCareApp.objects.get_or_create(
            cc_app_id=app_data["id"],
            cc_domain=domain,
            organization=organization,
            hq_server=hq_server,
            defaults=defaults,
        )
        if not created and update_existing:
            update_fields = ["name", "hq_server", "modified_by"]
            app.name = app_data["name"]
            app.hq_server = hq_server
            app.modified_by = self.user.email
            if app_type == "learn":
                app.description = self.cleaned_data["learn_app_description"]
                app.passing_score = self.cleaned_data["learn_app_passing_score"]
                update_fields.extend(["description", "passing_score"])
            app.save(update_fields=update_fields)
        return app

    def save(self, commit=True):
        opportunity = super().save(commit=False)
        organization = Organization.objects.get(slug=self.org_slug)
        hq_server = self.cleaned_data["hq_server"]

        learn_app = None
        if self.uses_learn_app():
            learn_app = self._build_commcare_app(
                app_type="learn",
                organization=organization,
                hq_server=hq_server,
                created_by=self.user.email,
                update_existing=False,
            )
        deliver_app = self._build_commcare_app(
            app_type="deliver",
            organization=organization,
            hq_server=hq_server,
            created_by=self.user.email,
            update_existing=False,
        )

        opportunity.learn_app = learn_app
        opportunity.deliver_app = deliver_app

        if not getattr(opportunity, "created_by", None):
            opportunity.created_by = self.user.email
        opportunity.modified_by = self.user.email

        opportunity.organization = self.cleaned_data.get("organization")
        # Absent from cleaned_data when the access redesign switch is off, in which case
        # Opportunity.save() falls back to the program's organization.
        if "supervising_organization" in self.cleaned_data:
            opportunity.supervising_organization = self.cleaned_data["supervising_organization"]
        opportunity.program = self.program
        opportunity.currency = self.program.currency
        opportunity.country = self.program.country
        opportunity.delivery_type = self.program.delivery_type

        if not opportunity.pk and switch_is_active(AUTOMATIC_VISIT_VERIFICATION):
            opportunity.automatic_visit_verification = True

        opportunity.api_key = self.cleaned_data["api_key"]

        if commit:
            opportunity.save()
            if switch_is_active(OPPORTUNITY_CREDENTIALS):
                CredentialConfiguration.objects.get_or_create(
                    opportunity=opportunity,
                    defaults={
                        # Learn-less opportunities have no learning to credential.
                        "learn_level": UserCredential.LearnLevel.LEARN_PASSED if opportunity.learn_app else None,
                        "delivery_level": UserCredential.DeliveryLevel.TWENTY_FIVE,
                    },
                )
        return opportunity


class OpportunityInitUpdateForm(OpportunityInitForm):
    app_hint_text = "To switch apps, re-select the HQ Server field to see all app choices. All fields are mandatory."
    disabled_app_hint_text = (
        "Learn and Deliver apps and the API key cannot be changed after Connect Workers have joined. "
        "You can still edit the learn app description and passing score."
    )
    locked_learn_toggle_hint_text = (
        "Learn and Deliver apps, whether the opportunity uses a Learn app, and the API key cannot be changed after "
        "Connect Workers have joined."
    )
    editable_learn_details_hint_text = " You can still edit the learn app description and passing score."

    def __init__(self, *args, **kwargs):
        opportunity = kwargs.get("instance")
        self._disabled_fields = ()
        if opportunity and getattr(opportunity, "pk", None):
            self._is_learn_less = opportunity.learn_app_id is None
            self._has_existing_accesses = OpportunityAccess.objects.filter(opportunity=opportunity).exists()
            if self._has_existing_accesses:
                self.app_hint_text = self.disabled_app_hint_text

        super().__init__(*args, **kwargs)
        opportunity = self.instance

        if not getattr(opportunity, "pk", None):
            return

        for field_name in ("name", "short_description", "description", "currency", "country"):
            if field_name in self.fields:
                self.fields[field_name].initial = getattr(opportunity, field_name)

        self._set_initial_api_key(getattr(opportunity, "api_key", None))
        self._set_initial_app("learn", getattr(opportunity, "learn_app", None))
        self._set_initial_app("deliver", getattr(opportunity, "deliver_app", None))
        self._keep_own_apps_on_offer(opportunity)

        self.fields["organization"].initial = opportunity.organization
        if "supervising_organization" in self.fields:
            self.fields["supervising_organization"].initial = opportunity.supervising_organization

        if self._has_existing_accesses:
            self._disabled_fields = (
                "hq_server",
                "api_key",
                USES_LEARN_APP_FIELD,
                "learn_app_domain",
                "learn_app",
                "deliver_app_domain",
                "deliver_app",
            )
            for field_name in self._disabled_fields:
                if field_name in self.fields:
                    self.fields[field_name].disabled = True

    def _app_hint_text(self):
        if self._has_existing_accesses and USES_LEARN_APP_FIELD in self.fields:
            if self.uses_learn_app():
                return self.locked_learn_toggle_hint_text + self.editable_learn_details_hint_text
            return self.locked_learn_toggle_hint_text
        return self.app_hint_text

    def _set_initial_api_key(self, api_key):
        choices = [API_KEY_PLACEHOLDER_CHOICE]
        if api_key:
            choices.append((api_key.id, api_key.masked))
            self.fields["api_key"].initial = api_key.id
        self.fields["api_key"].widget.choices = choices

    def _keep_own_apps_on_offer(self, opportunity):
        """Tell the app selects which opportunity is being edited, so their reloads still offer its own apps
        rather than leaving them out as used by an active opportunity."""
        for app_type in ("learn", "deliver"):
            self.fields[f"{app_type}_app"].widget.attrs["hx-vals"] = json.dumps(
                {"opportunity": str(opportunity.opportunity_id)}
            )

    def _set_initial_app(self, app_type, app):
        if not app:
            return

        app_option_value = json.dumps({"id": app.cc_app_id, "name": app.name})
        self.fields[f"{app_type}_app"].widget.choices = [
            APP_PLACEHOLDER_CHOICE,
            (app_option_value, app.name),
        ]
        self.fields[f"{app_type}_app"].initial = app_option_value

        self.fields[f"{app_type}_app_domain"].widget.choices = [
            DOMAIN_PLACEHOLDER_CHOICE,
            (app.cc_domain, app.cc_domain),
        ]
        self.fields[f"{app_type}_app_domain"].initial = app.cc_domain

        if app_type == "learn":
            self.fields["learn_app_description"].initial = app.description
            self.fields["learn_app_passing_score"].initial = app.passing_score

    def clean(self):
        cleaned_data = super().clean()
        if self._has_existing_accesses:
            for field_name in self._disabled_fields:
                if field_name in self.data:
                    self.add_error(
                        field_name,
                        "This field cannot be edited after Connect Workers have joined the opportunity.",
                    )
        elif self._changes_learn_app() and OpportunityAccess.objects.filter(opportunity=self.instance).exists():
            # A worker joined after the page loaded, so the toggle wasn't locked when it was posted.
            self.add_error(
                USES_LEARN_APP_FIELD,
                "This field cannot be edited after Connect Workers have joined the opportunity.",
            )
        return cleaned_data

    def _changes_learn_app(self):
        had_learn_app = not self._is_learn_less
        return self.uses_learn_app() != had_learn_app

    def save(self, commit=True):
        opportunity = self.instance
        opportunity.organization = self.cleaned_data.get("organization")
        # Absent from cleaned_data when the access redesign switch is off, leaving the
        # opportunity's existing supervising organization untouched.
        if "supervising_organization" in self.cleaned_data:
            opportunity.supervising_organization = self.cleaned_data["supervising_organization"]
        opportunity.currency = self.program.currency
        opportunity.country = self.program.country

        created_by = opportunity.created_by or self.user.email
        hq_server = self.cleaned_data["hq_server"]

        had_learn_app = opportunity.learn_app_id is not None
        opportunity.learn_app = None
        if self.uses_learn_app():
            opportunity.learn_app = self._build_commcare_app(
                app_type="learn",
                organization=opportunity.organization,
                hq_server=hq_server,
                created_by=created_by,
                update_existing=True,
            )
        opportunity.deliver_app = self._build_commcare_app(
            app_type="deliver",
            organization=opportunity.organization,
            hq_server=hq_server,
            created_by=created_by,
            update_existing=True,
        )

        opportunity.modified_by = self.user.email
        opportunity.api_key = self.cleaned_data["api_key"]

        if commit:
            opportunity.save()
            if had_learn_app and opportunity.learn_app is None:
                # Learn-less opportunities have no learning to credential.
                CredentialConfiguration.objects.filter(opportunity=opportunity).update(learn_level=None)
        return opportunity


def fixed_server_api_key_choices(opportunity, user):
    """Options for the Edit page's key select: the opportunity's current key, labelled with who added it, then the
    user's own keys on its HQ server. The form and the reload after a key is added share it, so the current key
    stays."""
    current_key = opportunity.api_key
    if current_key:
        owner = current_key.user
        label = gettext("{key} (added by {owner})").format(key=current_key.masked, owner=owner.name or str(owner))
        choices = [(current_key.id, label)]
    else:
        # A placeholder stops the browser preselecting one of the user's keys.
        choices = [("", _("Select an API key"))]
    own_keys = _own_api_keys(user, opportunity.hq_server_id, exclude=current_key)
    return choices + [(key.id, key.masked) for key in own_keys]


def reloaded_api_key_selection(choices, pending, opportunity):
    """The option to select when the key list reloads: the admin's unsaved pick, if it is still offered, so adding
    another key doesn't silently put the opportunity's current key back. Otherwise the current key."""
    offered = {str(value) for value, _label in choices}
    if pending is not None and str(pending) in offered:
        return str(pending)
    return str(opportunity.api_key_id or "")


def _fixed_server_api_key_attrs(opportunity, org_slug):
    # The HQ server can't change here, so the list reloads from the opportunity rather than a server select.
    return {
        "hx-get": reverse(
            "program:opportunity_api_key_options",
            args=(org_slug, opportunity.program.program_id, opportunity.opportunity_id),
        ),
        "hx-trigger": "reload_api_keys from:body",
        "hx-target": "this",
    }


def _own_api_keys(user, hq_server_id, exclude=None):
    keys = HQApiKey.objects.filter(user=user, hq_server_id=hq_server_id)
    if exclude:
        keys = keys.exclude(pk=exclude.pk)
    return keys.order_by("-date_created")


API_KEY_NOT_ALLOWED = _("Select one of your own API keys for this HQ server.")
API_KEY_CANNOT_CREATE_MOBILE_WORKERS = _(
    "This API key can't create mobile workers on domain \"{domain}\", so new Connect Workers can't start "
    'learning. Its HQ user needs the "Edit Mobile Workers" and "Access APIs" permissions there.'
)


def _allowed_api_key(key_id, *, user, hq_server, opportunity):
    """The posted HQ API key, if the user may put it on the opportunity. Raises ValidationError otherwise.

    The user may pick one of their own keys on the selected HQ server. While the opportunity stays on its HQ
    server they may also keep its current key, which can belong to a colleague.
    """
    if hq_server is None:
        raise forms.ValidationError(API_KEY_NOT_ALLOWED)

    allowed_keys = _own_api_keys(user, hq_server.pk)
    if hq_server.pk == _current_hq_server_id(opportunity):
        allowed_keys |= HQApiKey.objects.filter(pk=opportunity.api_key_id)

    try:
        return allowed_keys.select_related("hq_server", "user").get(pk=key_id)
    except (HQApiKey.DoesNotExist, TypeError, ValueError):  # unknown id, or one that isn't a number
        raise forms.ValidationError(API_KEY_NOT_ALLOWED)


def _current_hq_server_id(opportunity):
    """The opportunity's HQ server. Opportunities from before hq_server was recorded have none, so the server of
    their key stands in."""
    if opportunity.hq_server_id:
        return opportunity.hq_server_id
    return opportunity.api_key.hq_server_id if opportunity.api_key else None


def _clean_app_domain(domain):
    """The domain is posted as free text and goes into HQ URLs, so it must be a project space name, never `../`
    or a query string."""
    if not is_valid_hq_domain_name(domain):
        raise forms.ValidationError(_("Enter a valid project space name."))
    return domain


def _stored_apps(opportunity):
    """The opportunity's apps as `(app_type, cc_domain, cc_app_id)`, the shape `_verify_api_key_access` takes."""
    apps = (("learn", opportunity.learn_app), ("deliver", opportunity.deliver_app))
    return [(app_type, app.cc_domain, app.cc_app_id) for app_type, app in apps if app]


def _verify_api_key_access(form, api_key, apps):
    """On an otherwise valid form, ask HQ whether `api_key` can fetch each `(app_type, cc_domain, cc_app_id)` in
    `apps` and create mobile workers in their domains, which every new worker needs to start learning. Adds one
    failure to the form: the first access denial if there is one, since retrying won't fix it, otherwise the first
    other failure.

    Skipped only when the key and the apps are both what the opportunity already stores: a kept key may belong to
    a colleague, so pointing it at different apps needs the same check as a new key."""
    if form.errors or not api_key:
        return
    if api_key.id == form.instance.api_key_id and apps == _stored_apps(form.instance):
        return
    checks = _api_key_checks(apps)
    errors = check_api_key_access(api_key, [path for path, _refusal in checks])
    for (_path, refusal), error in zip(checks, errors):
        if isinstance(error, CommCareHQAccessDenied):
            form.add_error("api_key", refusal)
            return
    if error := next((error for error in errors if error), None):
        # Unreachable, 5xx, rate limited, ...: not the key's fault, so don't blame it.
        logger.warning("HQ API key check failed for opportunity %s", form.instance.pk, exc_info=error)
        form.add_error("api_key", gettext("Could not reach CommCare HQ to check this API key. Please try again."))


def _api_key_checks(apps):
    """The `(path, refusal)` pairs to check the key with: each app in `apps`, then the mobile workers of each of
    their domains. `refusal` is the form error to show when HQ refuses the key that path."""
    app_checks = [
        (
            app_path(domain, app_id),
            gettext('This API key cannot access the {app_type} app on domain "{domain}".').format(
                app_type=app_type, domain=domain
            ),
        )
        for app_type, domain, app_id in apps
    ]
    mobile_worker_checks = [
        (mobile_workers_path(domain), API_KEY_CANNOT_CREATE_MOBILE_WORKERS.format(domain=domain))
        for domain in sorted({domain for _app_type, domain, _app_id in apps})
    ]
    return app_checks + mobile_worker_checks


class OpportunityFinalizeForm(forms.ModelForm):
    class Meta:
        model = Opportunity
        fields = [
            "start_date",
            "end_date",
            "total_budget",
        ]
        widgets = {
            "start_date": DATE_INPUT,
            "end_date": DATE_INPUT,
        }

    def __init__(self, *args, **kwargs):
        self.opportunity = kwargs.pop("opportunity")
        self.current_start_date = kwargs.pop("current_start_date")
        self.is_start_date_readonly = self._is_start_date_locked()
        super().__init__(*args, **kwargs)

        payment_calculation_string = (
            f"id_total_budget.value = ({self.opportunity.budget_per_user()} * parseInt(this.value || 0))"
        )

        self.helper = FormHelper(self)
        self.helper.layout = Layout(
            Row(
                Field("start_date", wrapper_class="flex-1"),
                Field("end_date", wrapper_class="flex-1"),
                Field(
                    "max_users",
                    oninput=payment_calculation_string,
                ),
                Field("total_budget", readonly=True, wrapper_class="form-group "),
                css_class="grid grid-cols-2 gap-6",
            ),
            Row(Submit("submit", "Submit", css_class="button button-md primary-dark"), css_class="flex justify-end"),
        )

        self.fields["max_users"] = forms.IntegerField(
            label="Max Connect Workers", initial=self.instance.budgeted_workers
        )
        # The opportunity's dates must cover every payment unit: it starts on or before the first unit date and
        # ends on or after the last
        first_unit_date, last_unit_date = payment_unit_date_bounds(self.opportunity)
        self.fields["start_date"].disabled = self.is_start_date_readonly
        if self.is_start_date_readonly:
            self.fields["start_date"].help_text = gettext(
                "Start date can't be changed once it has passed, or once the opportunity has visits."
            )
        else:
            set_date_limits(
                field=self.fields["start_date"],
                earliest=now().date(),
                latest=first_unit_date,
                saved=self.current_start_date,
            )
            self.fields["start_date"].help_text = cover_units_help_text(on_or_before=first_unit_date)
        today = now().date()
        set_date_limits(
            field=self.fields["end_date"],
            earliest=max(today, last_unit_date or today),
            saved=self.instance.end_date,
        )
        self.fields["end_date"].help_text = cover_units_help_text(on_or_after=last_unit_date)

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data:
            if self.is_start_date_readonly:
                cleaned_data["start_date"] = self.current_start_date
            start_date = cleaned_data["start_date"]
            end_date = cleaned_data["end_date"]
            if end_date < now().date():
                self.add_error("end_date", gettext("Please enter the correct end date for this opportunity"))
            if not self.is_start_date_readonly and start_date < now().date():
                self.add_error("start_date", gettext("Start date can't be in the past."))
            if start_date >= end_date:
                self.add_error("end_date", gettext("End date must be after start date"))

            program = self.opportunity.program
            if not (program.start_date <= start_date <= program.end_date):
                self.add_error("start_date", gettext("Start date must be within the program's start and end dates."))

            if not (program.start_date <= end_date <= program.end_date):
                self.add_error("end_date", gettext("End date must be within the program's start and end dates."))

            total_budget_sum = (
                Opportunity.objects.filter(program=program)
                .exclude(id=self.opportunity.id)
                .aggregate(total=Sum("total_budget"))["total"]
                or 0
            )
            if total_budget_sum + cleaned_data["total_budget"] > program.budget:
                self.add_error("total_budget", gettext("Budget exceeds the program budget."))

            self._validate_dates_cover_payment_units(start_date, end_date)
            return cleaned_data

    def _is_start_date_locked(self):
        today = now().date()
        if self.current_start_date < today:
            return True
        # On its start day, once a visit may already be paid, moving the start later would leave it before the start
        return self.current_start_date == today and self.opportunity.has_payable_visits()

    def _validate_dates_cover_payment_units(self, start_date, end_date):
        if "start_date" in self.changed_data:
            self._validate_start_date_covers_payment_units(start_date)
        if "end_date" in self.changed_data:
            try:
                validate_payment_unit_end_date(self.opportunity, end_date)
            except ValidationError as e:
                self.add_error(None, e)

    def _validate_start_date_covers_payment_units(self, start_date):
        # A unit's blank date takes the opportunity's, so the start is checked against both of a unit's dates
        units = self.opportunity.paymentunit_set
        if unit := units.filter(start_date__lt=start_date).order_by("start_date").first():
            message = gettext("Start date can't be after the start date of payment unit %(name)s (%(date)s).")
            self.add_error("start_date", message % {"name": unit.name, "date": unit.start_date})
        elif unit := units.filter(end_date__lt=start_date).order_by("end_date").first():
            message = gettext("Start date can't be after the end date of payment unit %(name)s (%(date)s).")
            self.add_error("start_date", message % {"name": unit.name, "date": unit.end_date})


class VisitExportForm(forms.Form):
    format = forms.ChoiceField(choices=(("csv", "CSV"), ("xlsx", "Excel")), initial="csv")
    from_date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    to_date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    status = forms.MultipleChoiceField(
        choices=[("all", "All")] + VisitValidationStatus.choices,
        widget=forms.SelectMultiple(
            attrs={
                "hx-trigger": "change",
                "hx-target": "#visit-count-warning",
                "hx-include": "closest form",
            }
        ),
    )
    flatten_form_data = forms.BooleanField(initial=True, required=False)

    def __init__(self, *args, **kwargs):
        self.opportunity = kwargs.pop("opportunity")
        self.org_slug = kwargs.pop("org_slug")
        self.review_export = kwargs.pop("review_export", False)
        super().__init__(*args, **kwargs)

        visit_count_url = reverse(
            "opportunity:visit_export_count", args=(self.org_slug, self.opportunity.opportunity_id)
        )

        # if export is for review update the status and url
        if self.review_export:
            status_choices = [("all", "All")] + (
                VisitReviewStatus.choices if self.review_export else VisitValidationStatus.choices
            )
            self.fields["status"].choices = status_choices

            visit_count_url = f"{visit_count_url}?{urlencode({'review_export': 'true'})}"
        elif self.opportunity.automatic_visit_verification:
            self.fields["status"].choices = [
                (value, label)
                for value, label in self.fields["status"].choices
                if value != VisitValidationStatus.pending.value
            ]

        hx_attrs = {
            "hx-get": visit_count_url,
            "hx-trigger": "change",
            "hx-target": "#visit-count-warning",
            "hx-include": "closest form",
        }

        for field_name in ["from_date", "to_date"]:
            self.fields[field_name].widget.attrs.update(
                {"max": datetime.date.today().strftime("%Y-%m-%d"), **hx_attrs}
            )

        self.fields["status"].widget.attrs.update(hx_attrs)
        self.fields["format"].widget.attrs.update(hx_attrs)

        self.helper = FormHelper(self)

        self.helper.layout = Layout(
            Row(
                Field("format"),
                Row(
                    Field("from_date"),
                    Field("to_date"),
                    css_class="grid grid-cols-2 gap-6",
                ),
                Field("status"),
                Field(
                    "flatten_form_data",
                    css_class=CHECKBOX_CLASS,
                    wrapper_class="flex p-4 justify-between rounded-lg bg-gray-100",
                ),
                Div(
                    css_id="visit-count-warning",
                    css_class="text-sm text-center",
                ),
                css_class="flex flex-col",
            ),
        )
        self.helper.form_tag = False

    def clean_status(self):
        statuses = self.cleaned_data["status"]
        if not statuses or "all" in statuses:
            return []

        return [VisitValidationStatus(status) for status in statuses]


class ExportFormatForm(forms.Form):
    format = forms.ChoiceField(choices=(("csv", "CSV"), ("xlsx", "Excel")), initial="csv")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.helper = FormHelper(self)
        self.helper.layout = Layout(
            Row(Field("format"), css_class="flex flex-col"),
        )
        self.helper.form_tag = False


class OpportunityAccessCreationForm(forms.ModelForm):
    user = forms.ModelChoiceField(queryset=User.objects.filter(username__isnull=False))

    class Meta:
        model = OpportunityAccess
        fields = "__all__"


class AddBudgetExistingUsersForm(forms.Form):
    class AdjustmentType(TextChoices):
        INCREASE_VISITS = "increase_visits", _("Increase Visits")
        DECREASE_VISITS = "decrease_visits", _("Decrease Visits")

    number_of_visits = forms.IntegerField(
        widget=forms.NumberInput(attrs={"x-model": "numberOfVisits", "min": 1}),
        required=False,
        min_value=1,
        label=_("Number of Visits"),
    )
    end_date = forms.DateField(
        widget=forms.DateInput(
            attrs={
                "type": "date",
                "class": "form-input",
                "x-model": "end_date",
                "min": datetime.date.today().strftime("%Y-%m-%d"),
            }
        ),
        label="Extended Opportunity End date",
        required=False,
    )
    adjustment_type = forms.ChoiceField(
        choices=AdjustmentType.choices,
        widget=forms.RadioSelect(attrs={"x-model": "adjustmentType"}),
        required=False,
        label="",
    )

    def __init__(self, *args, **kwargs):
        opportunity_claims = kwargs.pop("opportunity_claims", [])
        self.opportunity = kwargs.pop("opportunity", None)
        super().__init__(*args, **kwargs)

        choices = [(opp_claim.id, opp_claim.id) for opp_claim in opportunity_claims]
        self.fields["selected_users"] = forms.MultipleChoiceField(choices=choices, widget=forms.CheckboxSelectMultiple)

    @cached_property
    def claim_limits(self):
        selected_users = self.cleaned_data.get("selected_users", [])
        return OpportunityClaimLimit.objects.filter(opportunity_claim__in=selected_users).select_related(
            "opportunity_claim__opportunity_access__user", "opportunity_claim__opportunity_access", "payment_unit"
        )

    def clean(self):
        cleaned_data = super().clean()
        selected_users = cleaned_data.get("selected_users")
        number_of_visits = cleaned_data.get("number_of_visits")
        adjustment_type = cleaned_data.get("adjustment_type")

        if not selected_users:
            raise forms.ValidationError({"selected_users": gettext("Please select workers to update.")})
        elif not number_of_visits and not cleaned_data.get("end_date"):
            raise forms.ValidationError(gettext("Please specify either number of visits or end date."))

        if number_of_visits and not adjustment_type:
            raise forms.ValidationError(
                {"adjustment_type": gettext("Please select an adjustment type for number of visits.")}
            )

        if number_of_visits and selected_users:
            self.budget_change = self._get_budget_change(number_of_visits)
            if adjustment_type == self.AdjustmentType.DECREASE_VISITS:
                self._validate_decrease_visits(number_of_visits)
            else:
                self._validate_budget_increase()

        return cleaned_data

    def _validate_decrease_visits(self, number_of_visits):
        claim_limits_list = list(self.claim_limits)
        completed_visits_map = self._get_completed_visits_map(claim_limits_list)

        invalid_users = []
        for claim_limit in claim_limits_list:
            if number_of_visits > claim_limit.max_visits:
                invalid_users.append(claim_limit.opportunity_claim)
                continue

            new_max_visits = claim_limit.max_visits - number_of_visits
            key = (claim_limit.opportunity_claim.opportunity_access.id, claim_limit.payment_unit.id)
            completed_count = completed_visits_map.get(key, 0)

            if new_max_visits < completed_count:
                invalid_users.append(claim_limit.opportunity_claim)

        if invalid_users:
            usernames_set = {user.opportunity_access.user.username for user in invalid_users}
            if len(usernames_set) <= 10:
                usernames = ", ".join(usernames_set)
                users_message = f"{gettext('user(s)')}: {usernames}"
            else:
                users_message = f"{len(usernames_set)} {gettext('user(s)')}"
            raise forms.ValidationError(
                {
                    "number_of_visits": gettext(
                        "Cannot decrease the number of visits for %(users)s."
                        " The visit count cannot be reduced below the number of already"
                        " completed visits or zero."
                    )
                    % {"users": users_message}
                }
            )

    def _get_completed_visits_map(self, claim_limits_list):
        """Visits used of each claim limit, as (worker, payment unit) -> visits to the busiest required deliver unit.

        The form receiver applies max_visits to each required deliver unit separately, and not to optional ones.
        """
        access_ids = {cl.opportunity_claim.opportunity_access.id for cl in claim_limits_list}
        payment_unit_ids = {cl.payment_unit.id for cl in claim_limits_list}
        visits_qs = (
            UserVisit.objects.filter(
                opportunity_access_id__in=access_ids,
                deliver_unit__payment_unit_id__in=payment_unit_ids,
                deliver_unit__optional=False,
            )
            .exclude(status__in=[VisitValidationStatus.over_limit, VisitValidationStatus.trial])
            .values("opportunity_access_id", "deliver_unit__payment_unit_id", "deliver_unit_id")
            .annotate(visit_count=Count("id"))
            .order_by()
        )
        visit_counts = {}
        for visit in visits_qs:
            key = (visit["opportunity_access_id"], visit["deliver_unit__payment_unit_id"])
            visit_counts[key] = max(visit_counts.get(key, 0), visit["visit_count"])
        return visit_counts

    def _get_budget_change(self, number_of_visits):
        if self.cleaned_data.get("adjustment_type") == self.AdjustmentType.DECREASE_VISITS:
            number_of_visits = -number_of_visits
        selected_claims = self.cleaned_data.get("selected_users", [])
        return sum(self.opportunity.per_visit_cost_by_claim(selected_claims).values()) * number_of_visits

    def clean_end_date(self):
        end_date = self.cleaned_data.get("end_date")
        if end_date and end_date < datetime.date.today():
            raise forms.ValidationError(gettext("End date cannot be in the past."))
        return end_date

    def _validate_budget_increase(self):
        # Lock the opportunity for the rest of the request so a concurrent claim or increase
        # cannot spend the same budget between this check and save().
        opportunity = Opportunity.objects.select_for_update().get(pk=self.opportunity.pk)
        if self.budget_change > opportunity.remaining_budget:
            raise forms.ValidationError(
                {"number_of_visits": gettext("The number of visits being increased exceeds the opportunity budget.")}
            )

    def save(self):
        selected_users = self.cleaned_data["selected_users"]
        number_of_visits = self.cleaned_data["number_of_visits"]
        end_date = self.cleaned_data["end_date"]

        if number_of_visits:
            if self.cleaned_data.get("adjustment_type") == self.AdjustmentType.DECREASE_VISITS:
                self.claim_limits.update(max_visits=F("max_visits") - number_of_visits)
            else:
                self.claim_limits.update(max_visits=F("max_visits") + number_of_visits)

        if end_date:
            OpportunityClaim.objects.filter(pk__in=selected_users).update(end_date=end_date)
            self.claim_limits.update(end_date=end_date)


class AddBudgetNewUsersForm(forms.Form):
    add_users = forms.IntegerField(
        required=False,
        label="Number Of Connect Workers",
        help_text="New Budget Added = Workers Added x Sum of Budget for Each Payment Unit.",
    )
    total_budget = forms.IntegerField(
        required=False,
        label="Opportunity Total Budget",
        help_text="Set a new total budget or leave it unchanged when using Number of workers.",
    )

    def __init__(self, *args, **kwargs):
        self.opportunity = kwargs.pop("opportunity", None)
        self.program_manager = kwargs.pop("program_manager", False)
        self.budget_per_user = self.opportunity.budget_per_user()

        super().__init__(*args, **kwargs)

        self.helper = FormHelper(self)
        self.helper.form_tag = False
        self.helper.layout = Layout(
            Row(Field("add_users"), Field("total_budget"), css_class="grid grid-cols-2 gap-4"),
            Row(Submit("submit", "Submit", css_class="button button-md primary-dark"), css_class="flex justify-end"),
        )

        self.fields["total_budget"].initial = self.opportunity.total_budget
        if self.opportunity.currency_code:
            self.fields["total_budget"].label += f" ({self.opportunity.currency_code})"

        self.fields["add_users"].widget.attrs.update(
            {
                "oninput": f"""
                id_total_budget.value =
                {self.opportunity.total_budget} +
                {self.budget_per_user} * parseInt(this.value || 0);
            """
            }
        )

    def clean(self):
        cleaned_data = super().clean()
        add_users = cleaned_data.get("add_users")
        total_budget = cleaned_data.get("total_budget")

        if not self.program_manager:
            raise forms.ValidationError("Only program managers are allowed to add budgets.")

        if not add_users and not total_budget:
            raise forms.ValidationError("Please provide either the number of users or a total budget.")

        self.budget_increase = self._validate_budget(add_users, total_budget)

        return cleaned_data

    def _validate_budget(self, add_users, total_budget):
        program = self.opportunity.program
        total_program_budget = program.budget
        claimed_program_budget = (
            Opportunity.objects.filter(program=program)
            .exclude(id=self.opportunity.id)
            .aggregate(total=Sum("total_budget"))["total"]
            or 0
        )

        if add_users:
            increased_budget = self.budget_per_user * add_users

            # Both fields were manually modified by the user — raising a validation error to prevent conflicts.
            if total_budget and total_budget != self.opportunity.total_budget + increased_budget:
                raise forms.ValidationError(
                    "Only one field can be updated at a time: either 'Number Of Connect Workers' or 'Total Budget'."
                )

            if self.opportunity.total_budget + increased_budget + claimed_program_budget > total_program_budget:
                raise forms.ValidationError({"add_users": "Budget exceeds program budget."})
        else:
            if total_budget < self.opportunity.claimed_budget:
                raise forms.ValidationError({"total_budget": "Total budget cannot be lesser than claimed budget."})

            if total_budget + claimed_program_budget > total_program_budget:
                raise forms.ValidationError({"total_budget": "Total budget exceeds program budget."})

            increased_budget = total_budget - self.opportunity.total_budget

        return increased_budget

    def save(self):
        self.opportunity.total_budget += self.budget_increase
        self.opportunity.save()


class PaymentUnitForm(forms.ModelForm):
    no_daily_limit = forms.BooleanField(required=False, label=_("No daily limit"))

    class Meta:
        model = PaymentUnit
        fields = [
            "name",
            "display_name",
            "description",
            "amount",
            "org_amount",
            "max_total",
            "max_daily",
            "start_date",
            "end_date",
        ]
        help_texts = {
            "display_name": _("Optional. Shown to workers in the Connect app. If blank, workers see the name."),
            "start_date": "Optional. If not specified opportunity start date applies to form submissions.",
            "end_date": "Optional. If not specified opportunity end date applies to form submissions.",
            "max_total": _("Required deliver units only."),
            "max_daily": _("Required deliver units only."),
        }
        widgets = {
            "max_daily": forms.NumberInput(attrs={"min": 1}),
            "start_date": DATE_INPUT,
            "end_date": DATE_INPUT,
        }
        labels = {
            "display_name": _("Display name"),
            "amount": _("Worker pay per visit"),
            "org_amount": _("Org pay per visit"),
            "max_total": _("Maximum visits per user"),
            "max_daily": _("Maximum visits per day"),
        }

    def __init__(self, *args, **kwargs):
        self.opportunity = kwargs.pop("opportunity", None)

        self.deliver_units = list(kwargs.pop("deliver_units", []))
        payment_units = kwargs.pop("payment_units", [])
        org_slug = kwargs.pop("org_slug")

        super().__init__(*args, **kwargs)

        self._prefill_pay_from_active_rate()
        self.fields["org_amount"].required = bool(self.opportunity)
        if not switch_is_active(OPTIONAL_DAILY_LIMIT):
            del self.fields["no_daily_limit"]
            self.fields["max_daily"].required = True
        elif self.instance.pk:
            self.fields["no_daily_limit"].initial = self.instance.max_daily is None
        # A paid visit could fall before any new start date, so the field is locked rather than left to fail
        if self.instance.pk and self.instance.has_payable_visits():
            self.fields["start_date"].disabled = True
            self.fields["start_date"].help_text = gettext(
                "Start date can't be changed because this payment unit already has visits."
            )
        if self.opportunity:
            self._set_date_limits()

        self.helper = FormHelper(self)
        self.helper.form_tag = False
        self.helper.layout = self._build_layout(org_slug)
        self._add_unit_fields(payment_units)
        self._add_deliver_unit_display_name_fields()
        if PaymentUnit.objects.filter(pk=self.instance.pk).exists():
            self._set_initial_units(payment_units)
        for field_name in ("required_deliver_units", "optional_deliver_units"):
            self.fields[field_name].deliver_unit_rows = self._deliver_unit_rows(field_name)

    def _prefill_pay_from_active_rate(self):
        if not self.instance.pk:
            return
        rate = self.instance.active_pay_rate()
        self.initial["amount"] = rate.flw_amount
        self.initial["org_amount"] = rate.org_amount

    def save(self, commit=True):
        payment_unit = super().save(commit)
        if commit:
            self._save_deliver_unit_display_names()
        return payment_unit

    def _build_layout(self, org_slug):
        deliver_unit_checkboxes_template = "opportunity/partials/deliver_unit_checkboxes.html"
        return Layout(
            Div(
                Row(
                    Column(Field("name"), Field("display_name"), Field("description")),
                    Column(
                        self.get_amounts_div(),
                        self.get_limits_div(),
                        Field("start_date"),
                        Field("end_date"),
                    ),
                    css_class="grid grid-cols-2 gap-4 p-6 card_bg",
                ),
                Row(
                    Field("required_deliver_units", template=deliver_unit_checkboxes_template),
                    Field("payment_units"),
                    Field("optional_deliver_units", template=deliver_unit_checkboxes_template),
                    Div(
                        HTML(
                            f"""
                    <button type="button" class="button button-md outline-style" id="sync-button"
                    hx-post="{reverse("opportunity:sync_deliver_units", args=(org_slug, self.opportunity.pk))}"
                    hx-trigger="click" hx-swap="none" hx-on::after-request="alert(event?.detail?.xhr?.response);
                    event.detail.successful && location.reload();
                    this.removeAttribute('disabled'); this.innerHTML='Sync Deliver Units';""
                    hx-disabled-elt="this"
                    hx-on:click="this.innerHTML = 'Syncing...';">
                    <span id="sync-text">Sync Deliver Units</span>
                    </button>

                """
                        )
                    ),
                    css_class="grid grid-cols-2 gap-4 p-6 card_bg",
                ),
                Row(
                    Submit("submit", "Submit", css_class="button button-md primary-dark"), css_class="flex justify-end"
                ),
                css_class="flex flex-col gap-4",
            )
        )

    def _add_unit_fields(self, payment_units):
        deliver_unit_choices = [(deliver_unit.id, deliver_unit.name) for deliver_unit in self.deliver_units]
        payment_unit_choices = [(payment_unit.id, payment_unit.name) for payment_unit in payment_units]
        self.fields["required_deliver_units"] = forms.MultipleChoiceField(
            choices=deliver_unit_choices,
            widget=forms.CheckboxSelectMultiple,
            help_text="All of the selected Deliver Units are required for payment accrual.",
        )
        self.fields["optional_deliver_units"] = forms.MultipleChoiceField(
            choices=deliver_unit_choices,
            widget=forms.CheckboxSelectMultiple,
            help_text=(
                "Any one of these Deliver Units combined with all the required "
                "Deliver Units will accrue payment. Multiple Deliver Units can be selected."
            ),
            required=False,
        )
        self.fields["payment_units"] = forms.MultipleChoiceField(
            choices=payment_unit_choices,
            widget=forms.CheckboxSelectMultiple,
            help_text="The selected Payment Units need to be completed in order to complete this payment unit.",
            required=False,
        )

    def _add_deliver_unit_display_name_fields(self):
        for deliver_unit in self.deliver_units:
            self.fields[self._deliver_unit_display_name_field(deliver_unit)] = forms.CharField(
                label=self.fields["display_name"].label,
                help_text=_(
                    "Optional. Shown to workers in the Connect app. If blank, workers see the deliver unit name."
                ),
                initial=deliver_unit.display_name,
                max_length=DeliverUnit._meta.get_field("display_name").max_length,
                required=False,
            )

    def _set_initial_units(self, payment_units):
        deliver_units = self.instance.deliver_units.all()
        self.fields["required_deliver_units"].initial = [
            deliver_unit.pk for deliver_unit in filter(lambda x: not x.optional, deliver_units)
        ]
        self.fields["optional_deliver_units"].initial = [
            deliver_unit.pk for deliver_unit in filter(lambda x: x.optional, deliver_units)
        ]
        payment_units_initial = []
        for payment_unit in payment_units:
            if payment_unit.parent_payment_unit_id and payment_unit.parent_payment_unit_id == self.instance.pk:
                payment_units_initial.append(payment_unit.pk)
        self.fields["payment_units"].initial = payment_units_initial

    def _save_deliver_unit_display_names(self):
        # The display name input is disabled while its deliver unit is unticked, so unselected
        # deliver units submit nothing and must keep their stored name
        selected = {
            int(pk) for pk in self.cleaned_data["required_deliver_units"] + self.cleaned_data["optional_deliver_units"]
        }
        changed = []
        for deliver_unit in self.deliver_units:
            if deliver_unit.pk not in selected:
                continue
            display_name = self.cleaned_data[self._deliver_unit_display_name_field(deliver_unit)]
            if display_name != deliver_unit.display_name:
                deliver_unit.display_name = display_name
                changed.append(deliver_unit)
        DeliverUnit.objects.bulk_update(changed, ["display_name"])

    def _deliver_unit_rows(self, field_name):
        selected = {str(pk) for pk in self[field_name].value() or []}
        return [
            {
                "deliver_unit": deliver_unit,
                "selected": str(deliver_unit.pk) in selected,
                "display_name": self[self._deliver_unit_display_name_field(deliver_unit)],
            }
            for deliver_unit in self.deliver_units
        ]

    @staticmethod
    def _deliver_unit_display_name_field(deliver_unit):
        return f"deliver_unit_display_name_{deliver_unit.pk}"

    def get_amounts_div(self):
        fields = [
            Field("amount"),
        ]
        fields.append(Field("org_amount"))

        return Div(
            *fields,
            css_class="grid grid-cols-2 gap-4",
        )

    def get_limits_div(self):
        if "no_daily_limit" not in self.fields:
            return Row(Field("max_total"), Field("max_daily"), css_class="grid grid-cols-2 gap-4")

        no_daily_limit = json.dumps(bool(self["no_daily_limit"].value()))
        return Row(
            Field("max_total"),
            Div(
                Field(
                    "max_daily",
                    **{"x-bind:disabled": "noDailyLimit", "x-effect": "if (noDailyLimit) $el.value = ''"},
                ),
                Field(
                    "no_daily_limit",
                    wrapper_class="flex flex-row-reverse items-center justify-end gap-2 [&>label]:mb-0",
                    **{"x-model": "noDailyLimit"},
                ),
                **{"x-data": f"{{ noDailyLimit: {no_daily_limit} }}"},
            ),
            css_class="grid grid-cols-2 gap-4",
        )

    def clean(self):
        cleaned_data = super().clean()
        start_date = cleaned_data.get("start_date")
        end_date = cleaned_data.get("end_date")
        if start_date and end_date and end_date < start_date:
            raise ValidationError({"end_date": "End date cannot be earlier than start date."})
        if self.opportunity:
            # Only new or changed dates, so units made before this rule can still be edited
            try:
                self.opportunity.validate_payment_unit_dates(
                    start_date if "start_date" in self.changed_data else None,
                    end_date if "end_date" in self.changed_data else None,
                )
            except ValidationError as e:
                self.add_error(None, e)

        required_deliver_units = set(cleaned_data.get("required_deliver_units", []))
        if required_deliver_units & set(cleaned_data.get("optional_deliver_units", [])):
            self.add_error("optional_deliver_units", _("A deliver unit cannot be both required and optional."))

        if cleaned_data.get("no_daily_limit"):
            cleaned_data["max_daily"] = None
        elif cleaned_data.get("max_daily") is None and "max_daily" not in self.errors:
            self.add_error("max_daily", _("Enter a daily limit or mark this payment unit as having no daily limit."))

        self._validate_budget_covers_claimants(cleaned_data)

        return cleaned_data

    def clean_start_date(self):
        # Once a visit may be paid the field is locked (see __init__). Before that, a start date can't be cleared
        # or moved into the past
        start_date = self.cleaned_data.get("start_date")
        if not self.instance.pk or "start_date" not in self.changed_data:
            return start_date
        if not start_date:
            raise ValidationError(_("Start date can't be cleared once it has been set."))
        today = now().date()
        if start_date < today:
            raise ValidationError(_("Start date can't be in the past."))
        return start_date

    def _set_date_limits(self):
        opportunity = self.opportunity
        help_text = format_date_range(opportunity.start_date, opportunity.end_date)
        set_date_limits(
            field=self.fields["end_date"],
            earliest=opportunity.start_date,
            latest=opportunity.end_date,
            saved=self.instance.end_date,
        )
        self.fields["end_date"].help_text = help_text
        if self.fields["start_date"].disabled:
            return
        earliest = opportunity.start_date
        # Only an edit is held to today or later (see clean_start_date)
        if self.instance.pk:
            earliest = max(earliest, now().date())
        set_date_limits(
            field=self.fields["start_date"],
            earliest=earliest,
            latest=opportunity.end_date,
            saved=self.instance.start_date,
        )
        self.fields["start_date"].help_text = help_text

    def _validate_budget_covers_claimants(self, cleaned_data):
        """
        Reject the create/edit if the budget can't give every existing claimant the full limit.
        """
        max_total = cleaned_data.get("max_total")
        amount = cleaned_data.get("amount")
        if max_total is None or amount is None:
            return

        proposed_unit = PaymentUnit(max_total=max_total, amount=amount, org_amount=cleaned_data.get("org_amount") or 0)
        other_units = self.opportunity.paymentunit_set.exclude(pk=self.instance.pk).prefetch_related("pay_rates")

        self.opportunity.validate_budget_for_payment_units([proposed_unit, *other_units])


def set_date_limits(field, earliest=None, latest=None, saved=None):
    # Greys out dates the server would reject; the server checks still apply.
    # The server accepts an unchanged saved date, and the browser won't submit a form whose value is out of range
    if saved:
        earliest = earliest and min(earliest, saved)
        latest = latest and max(latest, saved)
    if earliest:
        field.widget.attrs["min"] = earliest.isoformat()
    if latest:
        field.widget.attrs["max"] = latest.isoformat()


def validate_payment_unit_end_date(opportunity, end_date):
    # A unit's blank date takes the opportunity's, so the end is checked against both of a unit's dates
    units = opportunity.paymentunit_set
    if unit := units.filter(end_date__gt=end_date).order_by("-end_date").first():
        message = gettext("End date can't be before the end date of payment unit %(name)s (%(date)s).")
        raise ValidationError({"end_date": message % {"name": unit.name, "date": unit.end_date}})
    if unit := units.filter(start_date__gt=end_date).order_by("-start_date").first():
        message = gettext("End date can't be before the start date of payment unit %(name)s (%(date)s).")
        raise ValidationError({"end_date": message % {"name": unit.name, "date": unit.start_date}})


def payment_unit_date_bounds(opportunity):
    dates = opportunity.paymentunit_set.aggregate(
        min_start=Min("start_date"),
        min_end=Min("end_date"),
        max_start=Max("start_date"),
        max_end=Max("end_date"),
    )

    earliest = min(
        (d for d in (dates["min_start"], dates["min_end"]) if d),
        default=None,
    )
    latest = max(
        (d for d in (dates["max_start"], dates["max_end"]) if d),
        default=None,
    )

    return earliest, latest


def cover_units_help_text(on_or_before=None, on_or_after=None):
    if on_or_before:
        return gettext("Today to %(date)s (first payment unit start).") % {"date": date_format(on_or_before)}
    if on_or_after:
        return gettext("%(date)s or later (last payment unit end).") % {"date": date_format(on_or_after)}
    return ""


def format_date_range(start_date, end_date):
    if end_date:
        return gettext("Within the opportunity's dates: %(start)s – %(end)s.") % {
            "start": date_format(start_date),
            "end": date_format(end_date),
        }
    return gettext("From the opportunity's start date: %(start)s.") % {"start": date_format(start_date)}


class SendMessageMobileUsersForm(forms.Form):
    title = forms.CharField(
        empty_value="Notification from Connect",
        required=False,
    )
    body = forms.CharField(widget=forms.Textarea)

    def __init__(self, *args, **kwargs):
        users = kwargs.pop("users", [])
        super().__init__(*args, **kwargs)

        self.helper = FormHelper(self)
        self.helper.layout = Layout(
            Field("selected_users"),
            Field("title"),
            Field("body"),
            Submit(name="submit", value="Submit"),
        )

        choices = [(user.pk, user.username) for user in users]
        self.fields["selected_users"] = forms.MultipleChoiceField(choices=choices)


class OpportunityVerificationFlagsConfigForm(forms.ModelForm):
    class Meta:
        model = OpportunityVerificationFlags
        fields = ("duplicate", "gps", "location", "form_submission_start", "form_submission_end")
        widgets = {
            "form_submission_start": forms.TimeInput(attrs={"type": "time", "class": "form-control"}),
            "form_submission_end": forms.TimeInput(attrs={"type": "time", "class": "form-control"}),
        }
        labels = {
            "duplicate": _("Check Duplicates"),
            "gps": _("Check GPS"),
            "form_submission_start": _("Start Time"),
            "form_submission_end": _("End Time"),
            "location": _("Location Distance"),
        }
        help_texts = {
            "location": _("Minimum distance between form locations (metres)"),
            "duplicate": _("Flag duplicate form submissions for an entity."),
            "gps": _("Flag forms with no location information."),
        }

    def __init__(self, *args, **kwargs):
        self.opportunity = kwargs.pop("opportunity")
        super().__init__(*args, **kwargs)

        self.helper = FormHelper(self)
        self.helper.form_tag = False

        self.auto_verify = self.opportunity.automatic_visit_verification

        form_submission_hour_fields = (
            Fieldset(
                _("Form Submission Hours"),
                Row(
                    Field("form_submission_start"),
                    Field("form_submission_end"),
                    css_class="grid grid-cols-2 gap-2",
                ),
            ),
        )

        if self.auto_verify:
            for field_name in ("duplicate", "gps", "location"):
                self.fields.pop(field_name, None)
            self.helper.layout = Layout(form_submission_hour_fields)
        else:
            self.helper.layout = Layout(
                Row(
                    Field("duplicate", css_class=f"{CHECKBOX_CLASS} block"),
                    Field("gps", css_class=f"{CHECKBOX_CLASS} block"),
                    css_class="grid grid-cols-2 gap-2",
                ),
                Row(Field("location")),
                form_submission_hour_fields,
            )
            self.fields["duplicate"].required = False
            self.fields["gps"].required = False
        if self.instance:
            self.fields["form_submission_start"].initial = self.instance.form_submission_start
            self.fields["form_submission_end"].initial = self.instance.form_submission_end

    def save(self, commit=True):
        instance = super().save(commit=False)
        if self.auto_verify:
            instance.duplicate = False
            instance.gps = False
            instance.location = 0
        if commit:
            instance.save()
        return instance


class DeliverUnitFlagsForm(forms.ModelForm):
    class Meta:
        model = DeliverUnitFlagRules
        fields = ("deliver_unit", "check_attachments", "duration")
        help_texts = {"duration": _("Minimum time to complete form (minutes)")}
        labels = {"check_attachments": _("Require Attachments")}

    def __init__(self, *args, **kwargs):
        self.opportunity = kwargs.pop("opportunity")
        super().__init__(*args, **kwargs)

        self.auto_verify = self.opportunity.automatic_visit_verification
        if self.auto_verify:
            self.fields.pop("check_attachments", None)

        self.helper = FormHelper(self)
        self.helper.form_tag = False
        if self.auto_verify:
            self.helper.layout = Layout(
                Row(
                    Column(Field("deliver_unit")),
                    Column(Field("duration")),
                    css_class="grid grid-cols-2 gap-2",
                ),
            )
        else:
            self.helper.layout = Layout(
                Row(
                    Column(Field("deliver_unit")),
                    Column(Field("check_attachments", css_class=CHECKBOX_CLASS)),
                    Column(Field("duration")),
                    css_class="grid grid-cols-3 gap-2",
                ),
            )
        self.fields["deliver_unit"] = forms.ModelChoiceField(
            queryset=DeliverUnit.objects.for_opportunity_including(self.opportunity, [self.instance.deliver_unit_id]),
            disabled=True,
            empty_label=None,
        )

    def save(self, commit=True):
        instance = super().save(commit=False)
        if self.auto_verify:
            instance.check_attachments = False
        if commit:
            instance.save()
        return instance

    def clean_deliver_unit(self):
        deliver_unit = self.cleaned_data["deliver_unit"]
        if (
            self.instance.pk is None
            and DeliverUnitFlagRules.objects.filter(deliver_unit=deliver_unit, opportunity=self.opportunity).exists()
        ):
            raise ValidationError("Flags are already configured for this Deliver Unit.")
        return deliver_unit


class FormJsonValidationRulesForm(forms.ModelForm):
    class Meta:
        model = FormJsonValidationRules
        fields = ("name", "deliver_unit", "question_path", "question_value")

    def __init__(self, *args, **kwargs):
        self.opportunity = kwargs.pop("opportunity")
        super().__init__(*args, **kwargs)

        self.helper = FormHelper(self)
        self.helper.form_tag = False
        self.helper.layout = Layout(
            Row(
                Column(Field("name")),
                Column(Field("question_path")),
                Column(Field("question_value")),
                css_class="grid grid-cols-3 gap-2",
            ),
            Field("deliver_unit"),
        )
        self.helper.render_hidden_fields = True

        saved_unit_ids = self.instance.deliver_unit.values_list("pk", flat=True) if self.instance.pk else []
        self.fields["deliver_unit"] = forms.ModelMultipleChoiceField(
            queryset=DeliverUnit.objects.for_opportunity_including(self.opportunity, saved_unit_ids),
            widget=forms.CheckboxSelectMultiple,
        )

    def clean_question_path(self):
        question_path = self.cleaned_data["question_path"].strip()
        try:
            parse_question_path(question_path)
        except JSONPathError as e:
            raise ValidationError(
                _("Enter a valid question path, e.g. form.group.question or /data/group/question (%(error)s)."),
                params={"error": e},
            )
        return question_path


class AudioAttachmentTranscribeForm(forms.ModelForm):
    class Meta:
        model = AudioAttachment
        fields = ["transcript", "translation"]
        labels = {
            "transcript": _("Transcript"),
            "translation": _("English Translation"),
        }
        widgets = {
            "transcript": forms.Textarea(
                attrs={
                    "rows": 6,
                    "placeholder": _("Type or paste the transcript..."),
                }
            ),
            "translation": forms.Textarea(
                attrs={
                    "rows": 6,
                    "placeholder": _("Type or paste the English translation..."),
                }
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.helper = FormHelper(self)
        self.helper.form_tag = False


class DeliveryTypeForm(ManagedOptionForm):
    locked_slug_help_text = _(
        "Reports, data exports and the Program API identify delivery types by it, so it can't change."
    )

    class Meta(ManagedOptionForm.Meta):
        model = DeliveryType


class BilledEntityForm(forms.ModelForm):
    slug_autofill = False

    class Meta:
        model = BilledEntity
        fields = ("name", "address", "is_active")
        widgets = {"address": forms.Textarea(attrs={"rows": 4})}
        help_texts = {
            "address": _('Printed line by line under the entity name in the invoice\'s "Bill to" section.'),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        has_invoices = self.instance.pk and self.instance.has_invoices()
        if has_invoices:
            self.fields["name"].disabled = True
            self.fields["address"].disabled = True
            self.fields["address"].help_text = _(
                "Used by invoices, so the name and address can't change. To correct them, add a new entity and "
                "deactivate this one."
            )
        if self.instance.is_default:
            self.fields["is_active"].disabled = True
            self.fields["is_active"].help_text = _(
                "The default entity can't be deactivated. Make another entity the default first."
            )
        self.helper = FormHelper(self)
        self.helper.form_tag = False
        self.helper.disable_csrf = True
        self.helper.layout = Layout(
            Field("name"),
            Field("address"),
            Field("is_active", css_class=CHECKBOX_CLASS),
        )

    def clean(self):
        # Django ignores a disabled field's posted value, so without this a rename on a page opened before the
        # entity was used would be dropped while the save still reports success.
        cleaned_data = super().clean()
        for name in ("name", "address"):
            if self.fields[name].disabled and self._posted_change(name):
                self.add_error(name, _("Used by an invoice since you opened this page, so it can't change."))
        return cleaned_data

    def _posted_change(self, name):
        # A browser leaves disabled fields out of the POST, so a posted value means the page was opened while the
        # field was still editable. Textareas post \r\n line endings.
        posted = self.data.get(self.add_prefix(name))
        saved = getattr(self.instance, name) or ""
        return posted is not None and posted.replace("\r\n", "\n").strip() != saved.strip()
