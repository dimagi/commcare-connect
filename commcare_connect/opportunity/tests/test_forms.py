import datetime
import json
from decimal import Decimal
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
import time_machine
from allauth.socialaccount.models import SocialAccount
from crispy_forms.utils import render_crispy_form
from dateutil.relativedelta import relativedelta
from django.core.cache import cache
from django.utils import timezone
from django.utils.timezone import now
from waffle.testutils import override_switch

from commcare_connect.commcarehq.tests.factories import HQServerFactory
from commcare_connect.flags.flag_names import LEARN_LESS_OPPORTUNITIES
from commcare_connect.flags.switch_names import (
    AUTOMATIC_VISIT_VERIFICATION,
    ENABLE_PROGRAM_ACCESS_REDESIGN,
    OPPORTUNITY_CREDENTIALS,
    OPTIONAL_DAILY_LIMIT,
)
from commcare_connect.flags.tests.factories import FlagFactory
from commcare_connect.opportunity.app_xml import TaskUnit
from commcare_connect.opportunity.forms import (
    LEARN_APP_FIELDS,
    AddBudgetNewUsersForm,
    OpportunityChangeForm,
    OpportunityInitForm,
    OpportunityInitUpdateForm,
    OpportunityUserInviteForm,
    PaymentUnitForm,
)
from commcare_connect.opportunity.forms.assigned_tasks import (
    AddTaskTypeForm,
    CreateTaskForm,
    EditAssignedTaskForm,
    EditTaskTypeForm,
)
from commcare_connect.opportunity.forms.invoices import AutomatedPaymentInvoiceForm
from commcare_connect.opportunity.models import (
    AssignedTaskStatus,
    BilledEntity,
    CompletedWorkInvoice,
    CompletedWorkStatus,
    CredentialConfiguration,
    ExchangeRate,
    Opportunity,
    OpportunityActiveEvent,
    OpportunitySupervisingOrganizationEvent,
    PaymentInvoice,
    PaymentUnit,
    PaymentUnitRate,
    TaskTypeModeChoices,
    VisitValidationStatus,
)
from commcare_connect.opportunity.tests.factories import (
    AssignedTaskFactory,
    BilledEntityFactory,
    CommCareAppFactory,
    CompletedWorkFactory,
    DeliverUnitFactory,
    ExchangeRateFactory,
    HQApiKeyFactory,
    OpportunityAccessFactory,
    OpportunityClaimFactory,
    OpportunityFactory,
    PaymentInvoiceFactory,
    PaymentUnitFactory,
    TaskTypeFactory,
    UserVisitFactory,
)
from commcare_connect.opportunity.tests.form_helpers import (
    OpportunityInitFormTestBase,
    change_form,
    learn_less_enabled_on_page,
    mock_hq_app,
    mock_hq_mobile_workers,
    request_for,
)
from commcare_connect.program.helpers import eligible_supervising_organizations
from commcare_connect.program.models import ProgramApplicationStatus
from commcare_connect.program.tests.factories import ProgramApplicationFactory, ProgramFactory
from commcare_connect.program.utils import AccessLevel, org_opportunity_access
from commcare_connect.users.models import UserCredential
from commcare_connect.users.tests.factories import OrganizationFactory, UserFactory


@pytest.fixture
def valid_opportunity(organization):
    opp = OpportunityFactory(
        organization=organization,
        active=True,
        learn_app=CommCareAppFactory(cc_app_id="test_learn_app"),
        deliver_app=CommCareAppFactory(cc_app_id="test_deliver_app"),
        name="Test Opportunity",
        description="Test Description",
        short_description="Short Description",
        is_test=False,
        end_date=datetime.date.today() + datetime.timedelta(days=30),
    )
    PaymentUnitFactory(opportunity=opp)
    return opp


@pytest.mark.django_db
class TestOpportunityChangeForm:
    @pytest.fixture
    def base_form_data(self, valid_opportunity):
        return {
            "name": "Updated Opportunity",
            "description": "Updated Description",
            "short_description": "Updated Short Description",
            "active": True,
            "currency": "EUR",
            "country": valid_opportunity.country,
            "is_test": False,
            "delivery_type": valid_opportunity.delivery_type.id,
            "end_date": (datetime.date.today() + datetime.timedelta(days=60)).isoformat(),
            "users": "+1234567890\n+9876543210",
            "enable_credentials": True,
            "learn_level": None,
            "deliver_level": None,
        }

    def test_form_initialization(self, valid_opportunity):
        form = OpportunityChangeForm(instance=valid_opportunity)
        expected_fields = {
            "name",
            "description",
            "short_description",
            "active",
            "currency",
            "country",
            "is_test",
            "delivery_type",
            "end_date",
            "users",
        }
        assert all(field in form.fields for field in expected_fields)

        expected_initial = {
            "name": valid_opportunity.name,
            "description": valid_opportunity.description,
            "short_description": valid_opportunity.short_description,
            "active": valid_opportunity.active,
            "currency": valid_opportunity.currency.code,
            "country": valid_opportunity.country.code,
            "is_test": valid_opportunity.is_test,
            "delivery_type": valid_opportunity.delivery_type.id,
            "end_date": valid_opportunity.end_date,
        }
        assert all(form.initial.get(key) == value for key, value in expected_initial.items())

    @pytest.mark.parametrize(
        "field",
        [
            "name",
            "description",
            "short_description",
        ],
    )
    def test_required_fields(self, valid_opportunity, field, base_form_data):
        data = base_form_data.copy()
        data[field] = ""
        form = OpportunityChangeForm(data=data, instance=valid_opportunity)
        assert not form.is_valid()
        assert field in form.errors

    @pytest.mark.parametrize(
        "test_data",
        [
            pytest.param(
                {
                    "field": "end_date",
                    "value": "invalid-date",
                    "error_expected": True,
                    "error_message": "Enter a valid date.",
                },
                id="invalid_end_date",
            ),
            pytest.param(
                {
                    "field": "users",
                    "value": "  +1234567890  \n  +9876543210  ",
                    "error_expected": False,
                    "expected_clean": ["+1234567890", "+9876543210"],
                },
                id="valid_users_with_whitespace",
            ),
        ],
    )
    def test_field_validation(self, valid_opportunity, base_form_data, test_data):
        data = base_form_data.copy()
        data[test_data["field"]] = test_data["value"]
        form = OpportunityChangeForm(data=data, instance=valid_opportunity)
        if test_data["error_expected"]:
            assert not form.is_valid()
            assert test_data["error_message"] in str(form.errors[test_data["field"]])
        else:
            assert form.is_valid()
            if "expected_clean" in test_data:
                assert form.cleaned_data[test_data["field"]] == test_data["expected_clean"]

    @pytest.mark.parametrize(
        "unit_dates, end, expected_error",
        [
            ((None, 40), 30, "before the end date of payment unit"),
            ((40, None), 30, "before the start date of payment unit"),
            ((None, 40), 40, None),
        ],
    )
    def test_end_date_covers_payment_units(self, valid_opportunity, base_form_data, unit_dates, end, expected_error):
        valid_opportunity.start_date = _days_from_today(0)
        valid_opportunity.end_date = _days_from_today(60)
        valid_opportunity.save()
        start_date, end_date = map(_days_from_today, unit_dates)
        PaymentUnitFactory(opportunity=valid_opportunity, start_date=start_date, end_date=end_date)

        data = {**base_form_data, "end_date": _days_from_today(end).isoformat()}
        form = OpportunityChangeForm(data=data, instance=valid_opportunity)

        assert form.fields["end_date"].widget.attrs["min"] == str(_days_from_today(40))
        assert "or later (last payment unit end)" in form.fields["end_date"].help_text
        assert form.is_valid() is (expected_error is None), form.errors
        if expected_error:
            assert expected_error in form.errors["end_date"][0]

    @pytest.mark.parametrize("new_end, expect_error", [(5, True), (10, True), (11, False)])
    def test_end_date_after_start_date(self, valid_opportunity, base_form_data, new_end, expect_error):
        # With no payment unit dates to check against, the start date is the only lower bound in the future
        valid_opportunity.start_date = _days_from_today(10)
        valid_opportunity.end_date = _days_from_today(60)
        valid_opportunity.save()
        data = {**base_form_data, "end_date": _days_from_today(new_end).isoformat(), "users": ""}

        form = OpportunityChangeForm(data=data, instance=valid_opportunity)

        assert form.is_valid() is not expect_error, form.errors
        if expect_error:
            assert form.errors["end_date"] == ["End date must be after start date"]

    @pytest.mark.parametrize(
        "saved_end, new_end, expect_error",
        [
            (30, -1, True),
            (-5, -5, False),  # unchanged: an ended opportunity can still be edited
            (30, 0, False),
        ],
    )
    def test_end_date_in_past(self, valid_opportunity, base_form_data, saved_end, new_end, expect_error):
        valid_opportunity.start_date = _days_from_today(-30)
        valid_opportunity.end_date = _days_from_today(saved_end)
        valid_opportunity.save()
        data = {**base_form_data, "end_date": _days_from_today(new_end).isoformat(), "users": ""}

        form = OpportunityChangeForm(data=data, instance=valid_opportunity)

        earliest = min(_days_from_today(0), valid_opportunity.end_date)
        assert form.fields["end_date"].widget.attrs["min"] == str(earliest)
        assert form.is_valid() is not expect_error, form.errors
        if expect_error:
            assert form.errors["end_date"] == ["End date can't be in the past."]

    @pytest.mark.parametrize(
        "new_end, expect_error",
        [
            (None, True),  # end date unchanged: still ended
            (-1, True),
            (30, False),  # extended in the same submission
        ],
    )
    def test_invite_to_ended_opportunity(self, valid_opportunity, base_form_data, new_end, expect_error):
        valid_opportunity.start_date = _days_from_today(-30)
        valid_opportunity.end_date = _days_from_today(-1)
        valid_opportunity.save()
        end = valid_opportunity.end_date if new_end is None else _days_from_today(new_end)
        data = {**base_form_data, "end_date": end.isoformat(), "users": "+15555555555"}

        form = OpportunityChangeForm(data=data, instance=valid_opportunity)
        form.is_valid()

        assert ("users" in form.errors) is expect_error, form.errors
        if expect_error:
            assert "This opportunity has ended" in form.errors["users"][0]

    @pytest.mark.parametrize(
        "app_scenario",
        [
            pytest.param(
                {
                    "active_app_ids": ("unique_app1", "unique_app2"),
                    "new_app_ids": ("different_app1", "different_app2"),
                    "expected_valid": True,
                },
                id="unique_apps",
            ),
            pytest.param(
                {
                    "active_app_ids": ("shared_app1", "shared_app2"),
                    "new_app_ids": ("shared_app1", "shared_app2"),
                    "expected_valid": False,
                },
                id="reused_apps",
            ),
        ],
    )
    def test_app_reuse_validation(self, organization, base_form_data, app_scenario):
        opp1 = OpportunityFactory(
            organization=organization,
            active=True,
            learn_app=CommCareAppFactory(cc_app_id=app_scenario["active_app_ids"][0]),
            deliver_app=CommCareAppFactory(cc_app_id=app_scenario["active_app_ids"][1]),
        )
        PaymentUnitFactory(opportunity=opp1)

        inactive_opp = OpportunityFactory(
            organization=organization,
            active=False,
            learn_app=CommCareAppFactory(cc_app_id=app_scenario["new_app_ids"][0]),
            deliver_app=CommCareAppFactory(cc_app_id=app_scenario["new_app_ids"][1]),
        )

        PaymentUnitFactory(opportunity=inactive_opp)

        form = OpportunityChangeForm(data=base_form_data, instance=inactive_opp)

        assert form.is_valid() == app_scenario["expected_valid"]
        if not app_scenario["expected_valid"]:
            assert "Cannot reactivate opportunity with reused applications" in str(form.errors["active"])

    @pytest.mark.parametrize(
        "data_updates,expected_valid",
        [
            ({"additional_users": 5}, True),
            ({"additional_users": 10}, True),
            ({"additional_users": -5}, True),
        ],
    )
    def test_valid_combinations(self, valid_opportunity, base_form_data, data_updates, expected_valid):
        data = base_form_data.copy()
        data.update(data_updates)
        form = OpportunityChangeForm(data=data, instance=valid_opportunity)
        assert form.is_valid() == expected_valid

    @pytest.mark.parametrize("submitted_currency", ["EUR", "INVALID"])
    def test_currency_and_country_are_immutable(self, valid_opportunity, base_form_data, submitted_currency):
        """currency and country are disabled fields, so submitted values are ignored and the instance is preserved."""
        original_currency = valid_opportunity.currency
        original_country = valid_opportunity.country

        data = base_form_data.copy()
        data.update({"currency": submitted_currency, "country": "INVALID"})
        form = OpportunityChangeForm(data=data, instance=valid_opportunity)

        assert form.is_valid()
        opp = form.save()
        assert opp.currency == original_currency
        assert opp.country == original_country

    def test_for_incomplete_opp(self, base_form_data, valid_opportunity):
        data = data = base_form_data.copy()
        PaymentUnitRate.objects.filter(payment_unit__opportunity=valid_opportunity).delete()
        PaymentUnit.objects.filter(opportunity=valid_opportunity).delete()  # making opp incomplete explicitly
        form = OpportunityChangeForm(data=data, instance=valid_opportunity)
        assert not form.is_valid()
        assert "users" in form.errors
        assert "Please finish setting up the opportunity before inviting users." in form.errors["users"]

    @override_switch(OPPORTUNITY_CREDENTIALS, active=True)
    @pytest.mark.parametrize(
        "enable_credentials,learn_level,delivery_level",
        [
            (True, "LEARN_PASSED", "25_DELIVERIES"),
            (True, "LEARN_PASSED", "1000_DELIVERIES"),
            (True, "", "50_DELIVERIES"),
            (True, "LEARN_PASSED", ""),
            (False, "", ""),  # opt-out via toggle
        ],
    )
    def test_save_credential_issuer(
        self, valid_opportunity, base_form_data, enable_credentials, learn_level, delivery_level
    ):
        data = base_form_data.copy()
        data["enable_credentials"] = enable_credentials
        data["learn_level"] = learn_level
        data["delivery_level"] = delivery_level

        form = OpportunityChangeForm(data=data, instance=valid_opportunity)
        assert form.is_valid(), form.errors
        form.save()

        if enable_credentials:
            credential_issuer = CredentialConfiguration.objects.get(opportunity=valid_opportunity)
            assert credential_issuer.learn_level == (learn_level or None)
            assert credential_issuer.delivery_level == (delivery_level or None)
        else:
            assert not CredentialConfiguration.objects.filter(opportunity=valid_opportunity).exists()

    @override_switch(OPPORTUNITY_CREDENTIALS, active=True)
    def test_invalid_credential_levels(self, valid_opportunity, base_form_data):
        data = base_form_data.copy()
        data["learn_level"] = "INVALID_LEVEL"
        data["delivery_level"] = "INVALID_DELIVERY"

        form = OpportunityChangeForm(data=data, instance=valid_opportunity)
        assert not form.is_valid()
        assert "learn_level" in form.errors or "delivery_level" in form.errors

    def test_credential_switch(self, valid_opportunity):
        cache.clear()
        form = OpportunityChangeForm(instance=valid_opportunity)
        assert "learn_level" not in form.fields
        assert "delivery_level" not in form.fields
        assert "enable_credentials" not in form.fields

        with override_switch(OPPORTUNITY_CREDENTIALS, active=True):
            form = OpportunityChangeForm(instance=valid_opportunity)
            assert "learn_level" in form.fields
            assert "delivery_level" in form.fields
            assert "enable_credentials" in form.fields
            # No credential config exists for valid_opportunity → toggle defaults to False (opted out)
            assert form.fields["enable_credentials"].initial is False
            assert form.fields["learn_level"].initial == ""
            assert form.fields["delivery_level"].initial == ""


@pytest.mark.django_db
class TestOpportunityChangeFormLearnLess:
    @pytest.fixture(autouse=True)
    def credentials_switch(self):
        with override_switch(OPPORTUNITY_CREDENTIALS, active=True):
            yield

    def test_hides_learn_level_without_learn_app(self, opportunity):
        opportunity.learn_app = None
        opportunity.save()
        assert "learn_level" not in OpportunityChangeForm(instance=opportunity).fields

    def test_keeps_learn_level_with_learn_app(self, opportunity):
        assert "learn_level" in OpportunityChangeForm(instance=opportunity).fields

    def test_saves_no_learn_level_without_learn_app(self, opportunity):
        opportunity.learn_app = None
        opportunity.save()
        form = change_form(
            opportunity,
            None,
            enable_credentials="on",
            learn_level=UserCredential.LearnLevel.LEARN_PASSED,
            delivery_level=UserCredential.DeliveryLevel.TWENTY_FIVE,
        )
        assert form.is_valid(), form.errors

        form.save()

        assert CredentialConfiguration.objects.get(opportunity=opportunity).learn_level is None


@pytest.mark.django_db
class TestOpportunityInitUpdateForm:
    @pytest.fixture
    def opportunity(self, organization):
        opportunity = OpportunityFactory(organization=organization)

        ProgramApplicationFactory(
            organization=organization,
            program=opportunity.program,
            status=ProgramApplicationStatus.ACCEPTED,
        )

        learn_app = CommCareAppFactory(
            organization=organization,
            cc_app_id="existing-learn-id",
            cc_domain="existing-learn-domain",
            name="Existing Learn App",
            description="Existing learn description",
            passing_score=65,
            hq_server=opportunity.hq_server,
        )
        deliver_app = CommCareAppFactory(
            organization=organization,
            cc_app_id="existing-deliver-id",
            cc_domain="existing-deliver-domain",
            name="Existing Deliver App",
            hq_server=opportunity.hq_server,
        )
        opportunity.learn_app = learn_app
        opportunity.deliver_app = deliver_app
        opportunity.save(update_fields=["learn_app", "deliver_app"])
        return opportunity

    def _build_form_data(
        self,
        opportunity,
        *,
        learn_payload,
        learn_domain,
        learn_description,
        learn_score,
        deliver_payload,
        deliver_domain,
        name="updated opportunity",
        currency_code="EUR",
        include_disabled_fields=True,
        hq_server=None,
    ):
        data = {
            "name": name,
            "description": "updated opportunity description",
            "short_description": "updated short description",
            "currency": currency_code,
            "country": opportunity.country,
            "organization": opportunity.organization.pk,
            "learn_app_description": learn_description,
            "learn_app_passing_score": learn_score,
        }
        if include_disabled_fields and learn_payload is not None and deliver_payload is not None:
            data.update(
                {
                    "hq_server": hq_server if hq_server is not None else opportunity.hq_server.id,
                    "api_key": str(opportunity.api_key.id),
                    "learn_app_domain": learn_domain,
                    "learn_app": json.dumps(learn_payload),
                    "deliver_app_domain": deliver_domain,
                    "deliver_app": json.dumps(deliver_payload),
                }
            )
        elif include_disabled_fields:
            data["hq_server"] = hq_server if hq_server is not None else opportunity.hq_server.id
        return data

    def _valid_data(self, opportunity):
        return self._build_form_data(
            opportunity,
            learn_payload={"id": opportunity.learn_app.cc_app_id, "name": "learn"},
            learn_domain=opportunity.learn_app.cc_domain,
            learn_description="learn description",
            learn_score=70,
            deliver_payload={"id": opportunity.deliver_app.cc_app_id, "name": "deliver"},
            deliver_domain=opportunity.deliver_app.cc_domain,
        )

    def _locked_fields_data(self, opportunity):
        """What the edit form posts once workers have joined: the app fields are disabled, so they aren't sent."""
        return self._build_form_data(
            opportunity,
            learn_payload=None,
            learn_domain=None,
            learn_description="updated learn description",
            learn_score=91,
            deliver_payload=None,
            deliver_domain=None,
            include_disabled_fields=False,
            name="updated opportunity",
        )

    def _get_form(self, *, opportunity, data, user=None):
        user = user or opportunity.api_key.user
        return OpportunityInitUpdateForm(
            data=data,
            instance=opportunity,
            user=user,
            org_slug=opportunity.organization.slug,
            program=opportunity.program,
            learn_less_enabled=learn_less_enabled_on_page(user, opportunity.program, opportunity),
        )

    def test_app_selects_tell_the_app_list_which_opportunity_is_edited(self, opportunity):
        """So the reloaded app lists still offer the opportunity's own apps."""
        form = self._get_form(opportunity=opportunity, data=None)
        for field_name in ("learn_app", "deliver_app"):
            hx_vals = json.loads(form.fields[field_name].widget.attrs["hx-vals"])
            assert hx_vals == {"opportunity": str(opportunity.opportunity_id)}

    def test_keeping_the_key_and_apps_makes_no_hq_calls(self, opportunity, httpx_mock):
        # httpx_mock has no responses registered, so any HQ request fails the test.
        form = self._get_form(opportunity=opportunity, data=self._valid_data(opportunity), user=UserFactory())
        assert form.is_valid(), form.errors

    def test_kept_key_is_checked_against_new_apps(self, opportunity, httpx_mock):
        """The current key may belong to a colleague, so pointing it at other apps needs HQ's say-so."""
        mock_hq_app(httpx_mock, opportunity.api_key.hq_server, "new-learn-domain", "new-learn-id", status=403)
        mock_hq_app(httpx_mock, opportunity.api_key.hq_server, "new-deliver-domain", "new-deliver-id")
        for domain in ("new-learn-domain", "new-deliver-domain"):
            mock_hq_mobile_workers(httpx_mock, opportunity.api_key.hq_server, domain)
        data = self._build_form_data(
            opportunity,
            learn_payload={"id": "new-learn-id", "name": "new learn app"},
            learn_domain="new-learn-domain",
            learn_description="learn description",
            learn_score=70,
            deliver_payload={"id": "new-deliver-id", "name": "new deliver app"},
            deliver_domain="new-deliver-domain",
        )
        form = self._get_form(opportunity=opportunity, data=data, user=UserFactory())

        assert form.errors["api_key"] == ['This API key cannot access the learn app on domain "new-learn-domain".']

    @pytest.mark.parametrize("case", ["another_users_key", "current_key_on_changed_server"])
    def test_rejects_key(self, opportunity, case):
        if case == "another_users_key":
            change = {"api_key": str(HQApiKeyFactory(hq_server=opportunity.hq_server).id)}
        else:
            change = {"hq_server": HQServerFactory().id}
        data = self._valid_data(opportunity) | change
        form = self._get_form(opportunity=opportunity, data=data, user=UserFactory())
        assert not form.is_valid()
        assert form.errors["api_key"] == ["Select one of your own API keys for this HQ server."]

    def test_rejects_own_key_on_other_hq_server(self, opportunity):
        user = UserFactory()
        key = HQApiKeyFactory(user=user)
        data = self._valid_data(opportunity) | {"api_key": str(key.id)}
        assert "api_key" in self._get_form(opportunity=opportunity, data=data, user=user).errors

    @pytest.mark.parametrize("bad_id", ["999999", "abc"])
    def test_rejects_unknown_or_malformed_key_id(self, opportunity, bad_id):
        data = self._valid_data(opportunity) | {"api_key": bad_id}
        assert "api_key" in self._get_form(opportunity=opportunity, data=data).errors

    def test_current_key_owned_by_other_user_is_accepted(self, opportunity):
        data = self._valid_data(opportunity)
        form = self._get_form(opportunity=opportunity, data=data, user=UserFactory())
        assert form.is_valid(), form.errors
        assert form.save().api_key_id == opportunity.api_key_id

    def test_legacy_opportunity_without_hq_server_keeps_its_key(self, opportunity):
        """Opportunities from before hq_server was recorded keep their key on the server it belongs to."""
        data = self._valid_data(opportunity) | {"hq_server": opportunity.api_key.hq_server_id}
        Opportunity.objects.filter(pk=opportunity.pk).update(hq_server=None)
        opportunity.refresh_from_db()
        form = self._get_form(opportunity=opportunity, data=data, user=UserFactory())
        assert form.is_valid(), form.errors

    def test_updates_existing_linked_apps(self, opportunity):
        learn_app = opportunity.learn_app
        deliver_app = opportunity.deliver_app

        form_data = self._build_form_data(
            opportunity,
            learn_payload={"id": learn_app.cc_app_id, "name": "updated learn app"},
            learn_domain=learn_app.cc_domain,
            learn_description="updated learn description",
            learn_score=82,
            deliver_payload={"id": deliver_app.cc_app_id, "name": "updated deliver app"},
            deliver_domain=deliver_app.cc_domain,
        )

        form = self._get_form(opportunity=opportunity, data=form_data)
        assert form.is_valid(), form.errors

        updated_opportunity = form.save()
        updated_opportunity.refresh_from_db()
        learn_app.refresh_from_db()
        deliver_app.refresh_from_db()

        assert updated_opportunity.learn_app_id == learn_app.id
        assert learn_app.name == "updated learn app"
        assert learn_app.description == "updated learn description"
        assert learn_app.passing_score == 82

        assert updated_opportunity.deliver_app_id == deliver_app.id
        assert deliver_app.name == "updated deliver app"

        # currency is always taken from the program, ignoring the submitted "EUR" value
        assert updated_opportunity.currency == opportunity.program.currency

    @pytest.mark.usefixtures("hq_grants_app_access")
    def test_switching_to_new_apps_creates_fresh_records(self, opportunity):
        original_learn_app = opportunity.learn_app
        original_deliver_app = opportunity.deliver_app
        original_learn_name = original_learn_app.name
        original_deliver_name = original_deliver_app.name

        new_learn_payload = {"id": "new-learn-id", "name": "new learn app"}
        new_deliver_payload = {"id": "new-deliver-id", "name": "new deliver app"}

        form_data = self._build_form_data(
            opportunity,
            learn_payload=new_learn_payload,
            learn_domain="new-learn-domain",
            learn_description="new learn description",
            learn_score=90,
            deliver_payload=new_deliver_payload,
            deliver_domain="new-deliver-domain",
        )

        form = self._get_form(opportunity=opportunity, data=form_data)
        assert form.is_valid(), form.errors

        updated_opportunity = form.save()
        updated_opportunity.refresh_from_db()
        original_learn_app.refresh_from_db()
        original_deliver_app.refresh_from_db()

        assert original_learn_app.name == original_learn_name
        assert original_deliver_app.name == original_deliver_name

        assert updated_opportunity.learn_app.cc_app_id == new_learn_payload["id"]
        assert updated_opportunity.learn_app.cc_domain == "new-learn-domain"
        assert updated_opportunity.learn_app.name == "new learn app"
        assert updated_opportunity.learn_app.description == "new learn description"

        assert updated_opportunity.deliver_app.cc_app_id == new_deliver_payload["id"]
        assert updated_opportunity.deliver_app.cc_domain == "new-deliver-domain"
        assert updated_opportunity.deliver_app.name == "new deliver app"

        assert updated_opportunity.learn_app_id != original_learn_app.id
        assert updated_opportunity.deliver_app_id != original_deliver_app.id

    def test_disabled_fields_submission_errors(self, opportunity):
        learn_app = opportunity.learn_app
        deliver_app = opportunity.deliver_app
        OpportunityAccessFactory(opportunity=opportunity)

        form_data = self._build_form_data(
            opportunity,
            learn_payload={"id": "invalid learn-id", "name": "invalid Learn App"},
            learn_domain="invalid learn-domain",
            learn_description="updated learn description",
            learn_score=82,
            deliver_payload={"id": "invalid deliver-id", "name": "invalid Deliver App"},
            deliver_domain="invalid deliver-domain",
            hq_server=opportunity.hq_server.id,
        )

        form = self._get_form(opportunity=opportunity, data=form_data)
        assert not form.is_valid()
        assert "hq_server" in form.errors
        assert "api_key" in form.errors
        assert "learn_app" in form.errors
        assert "deliver_app" in form.errors

        learn_app.refresh_from_db()
        deliver_app.refresh_from_db()
        assert learn_app.cc_app_id != "invalid learn-id"
        assert deliver_app.cc_app_id != "invalid deliver-id"

    def test_updates_learn_details_when_fields_disabled(self, opportunity):
        OpportunityAccessFactory(opportunity=opportunity)
        learn_app = opportunity.learn_app

        form = self._get_form(opportunity=opportunity, data=self._locked_fields_data(opportunity))
        assert form.is_valid(), form.errors

        updated_opportunity = form.save()
        learn_app.refresh_from_db()

        assert updated_opportunity.learn_app_id == learn_app.id
        assert learn_app.description == "updated learn description"
        assert learn_app.passing_score == 91

    def _make_learn_less(self, opportunity):
        opportunity.learn_app = None
        opportunity.save(update_fields=["learn_app"])

    def _learn_less_data(self, opportunity, **overrides):
        data = self._build_form_data(
            opportunity,
            learn_payload={},
            learn_domain="",
            learn_description="",
            learn_score="",
            deliver_payload={"id": opportunity.deliver_app.cc_app_id, "name": "deliver"},
            deliver_domain=opportunity.deliver_app.cc_domain,
        )
        for field_name in LEARN_APP_FIELDS:
            data.pop(field_name, None)
        data.update(overrides)
        return data

    @pytest.mark.parametrize("has_learn_app", [True, False])
    def test_toggle_initial_reflects_learn_app(self, opportunity, learn_less_flag, has_learn_app):
        if not has_learn_app:
            self._make_learn_less(opportunity)
        form = self._get_form(opportunity=opportunity, data=None)
        assert form.fields["uses_learn_app"].initial is has_learn_app

    def test_flag_off_has_no_toggle(self, opportunity, clear_flag_cache):
        assert "uses_learn_app" not in self._get_form(opportunity=opportunity, data=None).fields

    @pytest.mark.parametrize("level", ["user", "organization", "opportunity"])
    def test_flag_level_shows_toggle(self, opportunity, clear_flag_cache, level):
        flag = FlagFactory(name=LEARN_LESS_OPPORTUNITIES, everyone=None)
        targets = {
            "user": (flag.users, opportunity.api_key.user),
            "organization": (flag.organizations, opportunity.program.organization),
            "opportunity": (flag.opportunities, opportunity),
        }
        relation, target = targets[level]
        relation.add(target)
        assert "uses_learn_app" in self._get_form(opportunity=opportunity, data=None).fields

    def test_toggle_shown_for_learn_less_opportunity_with_flag_off(self, opportunity, clear_flag_cache):
        self._make_learn_less(opportunity)
        form = self._get_form(opportunity=opportunity, data=self._learn_less_data(opportunity))
        assert "uses_learn_app" in form.fields
        assert form.is_valid(), form.errors
        assert form.save().learn_app is None

    @pytest.mark.usefixtures("hq_grants_app_access")
    @override_switch(OPPORTUNITY_CREDENTIALS, active=True)
    def test_switch_to_learn_less_clears_learn_app_and_learn_level(self, opportunity, learn_less_flag):
        CredentialConfiguration.objects.create(
            opportunity=opportunity,
            learn_level=UserCredential.LearnLevel.LEARN_PASSED,
            delivery_level=UserCredential.DeliveryLevel.TWENTY_FIVE,
        )
        form = self._get_form(opportunity=opportunity, data=self._learn_less_data(opportunity))
        assert form.is_valid(), form.errors

        updated_opportunity = form.save()

        assert updated_opportunity.learn_app is None
        credential_config = CredentialConfiguration.objects.get(opportunity=updated_opportunity)
        assert credential_config.learn_level is None
        assert credential_config.delivery_level == UserCredential.DeliveryLevel.TWENTY_FIVE

    @pytest.mark.usefixtures("hq_grants_app_access")
    def test_switch_back_to_learn_app(self, opportunity, learn_less_flag):
        learn_app = opportunity.learn_app
        data = {**self._valid_data(opportunity), "uses_learn_app": "on"}
        self._make_learn_less(opportunity)
        form = self._get_form(opportunity=opportunity, data=data)
        assert form.is_valid(), form.errors
        assert form.save().learn_app_id == learn_app.id

    def test_disabled_toggle_keeps_learn_app_when_workers_joined(self, opportunity, learn_less_flag):
        OpportunityAccessFactory(opportunity=opportunity)
        learn_app_id = opportunity.learn_app_id
        form_data = self._locked_fields_data(opportunity)

        form = self._get_form(opportunity=opportunity, data=form_data)

        assert form.fields["uses_learn_app"].disabled
        assert form.is_valid(), form.errors
        assert form.save().learn_app_id == learn_app_id

    def test_locked_learn_opportunity_still_requires_learn_details(self, opportunity, learn_less_flag):
        OpportunityAccessFactory(opportunity=opportunity)
        data = {**self._locked_fields_data(opportunity), "learn_app_description": "", "learn_app_passing_score": ""}

        form = self._get_form(opportunity=opportunity, data=data)

        assert "learn_app_description" in form.errors
        assert "learn_app_passing_score" in form.errors
        assert 'x-data="{ usesLearnApp: true }"' in render_crispy_form(form)

    @pytest.mark.usefixtures("hq_grants_app_access")
    @pytest.mark.parametrize("change", ["remove", "add"])
    def test_learn_app_change_rejected_when_worker_joined_after_page_load(self, opportunity, learn_less_flag, change):
        if change == "remove":
            data = self._learn_less_data(opportunity)
        else:
            data = {**self._valid_data(opportunity), "uses_learn_app": "on"}
            self._make_learn_less(opportunity)
        form = self._get_form(opportunity=opportunity, data=data)
        OpportunityAccessFactory(opportunity=opportunity)  # joins after the form was built

        assert "uses_learn_app" in form.errors

    def test_learn_less_with_workers_joined_stays_learn_less(self, opportunity, learn_less_flag):
        self._make_learn_less(opportunity)
        OpportunityAccessFactory(opportunity=opportunity)
        form_data = {
            key: value for key, value in self._locked_fields_data(opportunity).items() if key not in LEARN_APP_FIELDS
        }

        form = self._get_form(opportunity=opportunity, data=form_data)

        assert form.is_valid(), form.errors
        assert form.save().learn_app is None

    def test_posting_the_locked_toggle_is_rejected(self, opportunity, learn_less_flag):
        OpportunityAccessFactory(opportunity=opportunity)
        form = self._get_form(opportunity=opportunity, data={**self._valid_data(opportunity), "uses_learn_app": ""})
        assert "uses_learn_app" in form.errors

    def test_locked_hint_for_learn_less_skips_learn_fields(self, opportunity, learn_less_flag):
        self._make_learn_less(opportunity)
        OpportunityAccessFactory(opportunity=opportunity)
        html = render_crispy_form(self._get_form(opportunity=opportunity, data=None))
        assert OpportunityInitUpdateForm.locked_learn_toggle_hint_text in html
        assert OpportunityInitUpdateForm.editable_learn_details_hint_text.strip() not in html

    def test_hint_mentions_learn_choice_when_locked(self, opportunity, learn_less_flag):
        OpportunityAccessFactory(opportunity=opportunity)
        html = render_crispy_form(self._get_form(opportunity=opportunity, data=None))
        assert OpportunityInitUpdateForm.locked_learn_toggle_hint_text in html
        assert OpportunityInitUpdateForm.editable_learn_details_hint_text.strip() in html


@pytest.mark.django_db
@pytest.mark.usefixtures("hq_grants_app_access")
class TestOpportunityInitForm(OpportunityInitFormTestBase):
    def test_rejects_key_owned_by_another_user(self, opportunity):
        other_key = HQApiKeyFactory(hq_server=opportunity.hq_server)
        form = self._build_form(opportunity, extra_data={"api_key": str(other_key.id)})
        assert form.errors["api_key"] == ["Select one of your own API keys for this HQ server."]

    @pytest.mark.parametrize("switch_active", [True, False])
    def test_init_form_sets_automatic_visit_verification_from_global_switch(self, opportunity, switch_active):
        cache.clear()
        form = self._build_form(opportunity)
        assert form.is_valid(), form.errors

        with override_switch(AUTOMATIC_VISIT_VERIFICATION, active=switch_active):
            new_opportunity = form.save()
        new_opportunity.refresh_from_db()
        assert new_opportunity.pk != opportunity.pk
        assert new_opportunity.automatic_visit_verification is switch_active

    @pytest.mark.parametrize("switch_active", [True, False])
    def test_default_credential_config_on_new_opportunity(self, opportunity, switch_active):
        cache.clear()
        form = self._build_form(opportunity, extra_data={"name": "New opportunity with credentials"})
        assert form.is_valid(), form.errors

        with override_switch(OPPORTUNITY_CREDENTIALS, active=switch_active):
            new_opportunity = form.save()

        credential_config = CredentialConfiguration.objects.filter(opportunity=new_opportunity).first()
        if switch_active:
            assert credential_config is not None
            assert credential_config.learn_level == UserCredential.LearnLevel.LEARN_PASSED
            assert credential_config.delivery_level == UserCredential.DeliveryLevel.TWENTY_FIVE
        else:
            assert credential_config is None


@pytest.mark.django_db
class TestOpportunityInitFormLearnLess(OpportunityInitFormTestBase):
    """The create form with the learn_less_opportunities flag. HQ is mocked for the Deliver app only, so any
    request about a Learn app fails the test."""

    @staticmethod
    def _mock_deliver_app_only(httpx_mock, opportunity):
        deliver_app = opportunity.deliver_app
        mock_hq_app(httpx_mock, opportunity.hq_server, deliver_app.cc_domain, deliver_app.cc_app_id)
        mock_hq_mobile_workers(httpx_mock, opportunity.hq_server, deliver_app.cc_domain)

    def _learn_less_form(self, opportunity, **extra_data):
        form = self._build_form(opportunity, extra_data=extra_data)
        for field_name in LEARN_APP_FIELDS:
            form.data.pop(field_name, None)
        form.data.update(extra_data)
        return form

    def _valid_learn_less_form(self, httpx_mock, opportunity):
        self._mock_deliver_app_only(httpx_mock, opportunity)
        form = self._learn_less_form(opportunity)
        assert form.is_valid(), form.errors
        return form

    def test_flag_off_has_no_toggle(self, opportunity, clear_flag_cache):
        assert "uses_learn_app" not in self._build_form(opportunity).fields

    def test_flag_on_toggle_defaults_on(self, opportunity, learn_less_flag):
        form = OpportunityInitForm(**self._form_kwargs(opportunity))
        assert form.fields["uses_learn_app"].initial is True

    def test_toggle_renders_and_hides_learn_fields(self, opportunity, learn_less_flag):
        html = render_crispy_form(OpportunityInitForm(**self._form_kwargs(opportunity)))
        assert 'x-data="{ usesLearnApp: true }"' in html
        assert 'x-model="usesLearnApp"' in html
        assert 'x-show="usesLearnApp"' in html
        assert "Without a Learn app, workers get no training" in html

    def test_hidden_learn_fields_dont_block_browser_submit(self, opportunity, learn_less_flag):
        """Hidden inputs marked `required` stop the browser submitting, so the server enforces them instead."""
        form = OpportunityInitForm(**self._form_kwargs(opportunity))
        for field_name in LEARN_APP_FIELDS:
            assert "required" not in form[field_name].build_widget_attrs({})

    def test_create_learn_less(self, opportunity, learn_less_flag, httpx_mock):
        form = self._valid_learn_less_form(httpx_mock, opportunity)

        new_opportunity = form.save()

        assert new_opportunity.learn_app is None
        assert new_opportunity.deliver_app.cc_app_id == opportunity.deliver_app.cc_app_id

    def test_toggle_off_ignores_posted_learn_fields(self, opportunity, learn_less_flag, httpx_mock):
        self._mock_deliver_app_only(httpx_mock, opportunity)
        form = self._learn_less_form(
            opportunity,
            learn_app_domain="../bad",
            learn_app="not json",
            learn_app_passing_score="abc",
        )
        assert form.is_valid(), form.errors
        assert form.save().learn_app is None

    @pytest.mark.usefixtures("hq_grants_app_access")
    def test_toggle_on_still_requires_learn_fields(self, opportunity, learn_less_flag):
        form = self._learn_less_form(opportunity, uses_learn_app="on")
        assert set(LEARN_APP_FIELDS) <= set(form.errors)

    @pytest.mark.usefixtures("hq_grants_app_access")
    def test_toggle_on_creates_learn_app(self, opportunity, learn_less_flag):
        form = self._build_form(opportunity, extra_data={"uses_learn_app": "on"})
        assert form.is_valid(), form.errors
        assert form.save().learn_app.cc_app_id == opportunity.learn_app.cc_app_id

    @override_switch(OPPORTUNITY_CREDENTIALS, active=True)
    def test_learn_less_credentials_have_no_learn_level(self, opportunity, learn_less_flag, httpx_mock):
        form = self._valid_learn_less_form(httpx_mock, opportunity)

        credential_config = CredentialConfiguration.objects.get(opportunity=form.save())

        assert credential_config.learn_level is None
        assert credential_config.delivery_level == UserCredential.DeliveryLevel.TWENTY_FIVE


class TestAddBudgetNewUsersForm:
    @pytest.fixture(
        params=[
            (5, 1, 2, 2, 200),  # amount, org_pay, max_total, total_user, program_budget
        ]
    )
    def setup(self, request, program_manager_org, organization):
        amount, org_pay, max_total, total_user, program_budget = request.param

        self.budget_per_user = (amount + org_pay) * max_total  # 12
        self.opp_total_budget_initially = total_user * self.budget_per_user  # 24

        self.program = ProgramFactory(organization=program_manager_org, budget=program_budget)
        self.opportunity = OpportunityFactory(
            program=self.program,
            organization=organization,
            total_budget=self.opp_total_budget_initially,
        )
        PaymentUnitFactory(opportunity=self.opportunity, max_total=max_total, amount=amount, org_amount=org_pay)

    @pytest.mark.parametrize("num_new_users, expected_budget", [(3, 60), (5, 84)])
    def test_valid_add_users(self, setup, num_new_users, expected_budget):
        form_data = {"add_users": num_new_users}
        form = AddBudgetNewUsersForm(data=form_data, opportunity=self.opportunity, program_manager=True)

        assert form.is_valid()
        form.save()
        self.opportunity.refresh_from_db()
        assert self.opportunity.total_budget == self.opp_total_budget_initially + (
            num_new_users * self.budget_per_user
        )

    def test_valid_add_users_sums_all_payment_units(self, setup):
        PaymentUnitFactory(opportunity=self.opportunity, max_total=4, amount=3, org_amount=2)
        form = AddBudgetNewUsersForm(data={"add_users": 2}, opportunity=self.opportunity, program_manager=True)

        assert form.is_valid()
        form.save()
        self.opportunity.refresh_from_db()
        # Per user: (5 + 1) * 2 + (3 + 2) * 4 = 32
        assert self.opportunity.total_budget == self.opp_total_budget_initially + 2 * 32

    @pytest.mark.parametrize("num_new_users", [200, 500])
    def test_exceeding_program_budget(self, setup, num_new_users):
        form_data = {"add_users": num_new_users}
        form = AddBudgetNewUsersForm(data=form_data, opportunity=self.opportunity, program_manager=True)

        assert not form.is_valid()
        assert "add_users" in form.errors
        assert form.errors["add_users"][0] == "Budget exceeds program budget."

    def test_missing_input(self, setup):
        form_data = {}
        form = AddBudgetNewUsersForm(data=form_data, opportunity=self.opportunity, program_manager=True)

        assert not form.is_valid()
        assert "Please provide either the number of users or a total budget." in form.errors["__all__"]

    def test_non_program_manager_access(self, setup):
        form_data = {"add_users": 2}
        form = AddBudgetNewUsersForm(data=form_data, opportunity=self.opportunity, program_manager=False)

        assert not form.is_valid()
        assert "__all__" in form.errors
        assert "Only program managers are allowed to add budgets." in form.errors["__all__"]

    @pytest.mark.parametrize("new_budget, is_valid", [(150, True), (201, False)])
    def test_changing_total_budget(self, setup, new_budget, is_valid):
        form_data = {"total_budget": new_budget}
        form = AddBudgetNewUsersForm(data=form_data, opportunity=self.opportunity, program_manager=True)

        if is_valid:
            assert form.is_valid()
            form.save()
            self.opportunity.refresh_from_db()
            assert self.opportunity.total_budget == new_budget
        else:
            assert not form.is_valid()
            assert "total_budget" in form.errors
            assert form.errors["total_budget"][0] == "Total budget exceeds program budget."


@pytest.mark.django_db
class TestAutomatedPaymentInvoiceForm:
    def _custom_data(self, **extra):
        return {
            "date": "2025-11-06",
            "usd_currency": False,
            "amount": 100.0,
            "description": "Why",
            "title": "",
            "date_of_expense": "2025-11-05",
            **extra,
        }

    def _form(self, opportunity, invoice_type="custom", data=None, **kwargs):
        """Bound forms get the default bill_to unless `data` supplies one."""
        if data is not None:
            data = {"bill_to": BilledEntity.get_default().pk, **data}
        return AutomatedPaymentInvoiceForm(
            opportunity=opportunity, invoice_type=invoice_type, is_opportunity_pm=False, data=data, **kwargs
        )

    def _billable_work(self, opportunity):
        """One approved, unbilled delivery approved in October 2025, worth 100 to the worker and 20 to the org."""
        payment_unit = PaymentUnitFactory(opportunity=opportunity, amount=100, org_amount=20)
        cw = CompletedWorkFactory(
            opportunity_access__opportunity=opportunity,
            payment_unit=payment_unit,
            status=CompletedWorkStatus.approved,
            saved_approved_count=1,
        )
        cw.status_modified_date = datetime.date(2025, 10, 5)
        cw.save()
        return cw

    @pytest.fixture
    def entities(self, db):
        return {
            "default": BilledEntity.objects.get(is_default=True),
            "other": BilledEntityFactory(name="Dimagi South Africa"),
            "inactive": BilledEntityFactory(name="Old Entity", is_active=False),
        }

    def test_bill_to_lists_active_entities_with_default_selected(self, valid_opportunity, entities):
        field = self._form(valid_opportunity).fields["bill_to"]
        assert list(field.queryset) == [entities["default"], entities["other"]]
        assert field.initial == entities["default"]

    @pytest.mark.parametrize("choice", ["default", "other"])
    def test_saves_chosen_bill_to(self, valid_opportunity, entities, choice):
        ExchangeRateFactory(rate_date="2020-01-01")
        form = self._form(valid_opportunity, data=self._custom_data(bill_to=entities[choice].pk))
        assert form.is_valid(), form.errors
        assert form.save().bill_to == entities[choice]

    def test_bill_to_is_required(self, valid_opportunity):
        ExchangeRateFactory(rate_date="2020-01-01")
        form = self._form(valid_opportunity, data=self._custom_data(bill_to=""))
        assert not form.is_valid()
        assert "bill_to" in form.errors

    def test_read_only_shows_invoice_entity_even_if_deactivated(self, valid_opportunity, entities):
        invoice = PaymentInvoiceFactory(opportunity=valid_opportunity, bill_to=entities["other"])
        entities["other"].is_active = False
        entities["other"].save()
        form = self._form(valid_opportunity, instance=invoice, read_only=True)
        assert form.fields["bill_to"].initial == f"Dimagi South Africa\n{entities['other'].address}"
        assert form.fields["bill_to"].disabled

    def test_form_initialization(self, valid_opportunity):
        valid_opportunity.start_date = datetime.date(2025, 1, 15)
        valid_opportunity.save()

        form = AutomatedPaymentInvoiceForm(opportunity=valid_opportunity, is_opportunity_pm=False)

        assert form.fields["invoice_number"].initial
        assert form.fields["date"].initial == str(datetime.date.today())

        assert form.fields["start_date"].initial == "2025-01-01"

        today = datetime.date.today()
        last_day_of_previous_month = today.replace(day=1) + relativedelta(days=-1)
        assert form.fields["end_date"].initial == str(last_day_of_previous_month)

    def test_start_date_equal_to_first_unbilled_completed_work_month_start(self, valid_opportunity):
        cw = CompletedWorkFactory(
            status=CompletedWorkStatus.approved,
            opportunity_access__opportunity=valid_opportunity,
            saved_approved_count=1,
        )
        cw.status_modified_date = datetime.date(2025, 10, 5)
        cw.save()

        form = AutomatedPaymentInvoiceForm(
            opportunity=valid_opportunity, invoice_type="service_delivery", is_opportunity_pm=False
        )
        assert form.fields["start_date"].initial == str(datetime.date(2025, 10, 1))

        cw = CompletedWorkFactory(
            status=CompletedWorkStatus.approved,
            opportunity_access__opportunity=valid_opportunity,
            saved_approved_count=1,
        )
        cw.status_modified_date = datetime.date(2025, 10, 20)
        cw.save()

        form = AutomatedPaymentInvoiceForm(
            opportunity=valid_opportunity, invoice_type="service_delivery", is_opportunity_pm=False
        )
        assert form.fields["start_date"].initial == str(datetime.date(2025, 10, 1))

    def test_duplicate_invoice_number(self, valid_opportunity):
        ExchangeRateFactory(rate_date="2020-01-01")
        PaymentInvoiceFactory(opportunity=valid_opportunity, invoice_number="INV-001")

        form = self._form(
            valid_opportunity,
            invoice_type="custom",
            data={
                "invoice_number": "INV-001",
                "date": "2025-11-06",
                "usd_currency": False,
                "local_amount": 100.0,
                "start_date": None,
                "end_date": None,
                "description": "",
                "title": "",
            },
        )
        assert not form.is_valid()
        assert form.errors["invoice_number"][0] == "Please use a different invoice number"

    def test_valid_form(self, valid_opportunity):
        ExchangeRateFactory(rate_date="2020-01-01")

        form = self._form(
            valid_opportunity,
            invoice_type="custom",
            data={
                "date": "2025-11-06",
                "usd_currency": False,
                "amount": 100.0,
                "start_date": None,
                "end_date": None,
                "description": "A mandatory description",
                "title": "",
                "date_of_expense": "2025-11-05",
            },
        )
        assert form.is_valid()
        invoice = form.save()
        assert invoice.amount == 100.0
        assert invoice.date == datetime.date(2025, 11, 6)

    @patch("commcare_connect.opportunity.forms.invoices.bill_invoice")
    def test_non_service_delivery_form(self, mock_bill_invoice, valid_opportunity):
        ExchangeRateFactory(rate_date="2020-01-01")

        form = self._form(
            valid_opportunity,
            invoice_type="custom",
            data={
                "invoice_number": "INV-001",
                "date": "2025-11-06",
                "usd_currency": False,
                "amount": 100.0,
                "title": "Consulting Services Invoice",
                "start_date": "2025-10-01",
                "end_date": "2025-10-31",
                "description": "Monthly consulting services rendered.",
                "date_of_expense": "2025-11-05",
            },
        )
        assert form.is_valid()
        invoice = form.save()
        assert not invoice.service_delivery
        assert invoice.start_date is None
        assert invoice.end_date is None
        assert invoice.title is None
        mock_bill_invoice.assert_not_called()

    @pytest.mark.parametrize(
        "usd_currency, expected_amount, expected_amount_usd",
        [
            (False, Decimal("100.00"), Decimal("50.00")),
            (True, Decimal("200.00"), Decimal("100.00")),
        ],
    )
    def test_custom_invoice_converts_amount_with_one_rate_lookup(
        self, valid_opportunity, usd_currency, expected_amount, expected_amount_usd
    ):
        rate = ExchangeRateFactory(currency_code=valid_opportunity.currency_code, rate=2.0, rate_date="2025-11-01")

        form = self._form(
            valid_opportunity,
            data={
                "date": "2025-11-06",
                "usd_currency": usd_currency,
                "amount": 100.0,
                "title": "Ignored for custom invoices",
                "start_date": "2025-10-01",
                "end_date": "2025-10-31",
                "description": "A mandatory description",
                "date_of_expense": "2025-11-05",
            },
        )
        with patch.object(ExchangeRate, "latest_exchange_rate", wraps=ExchangeRate.latest_exchange_rate) as lookup:
            assert form.is_valid(), form.errors

        lookup.assert_called_once_with(valid_opportunity.currency_code, datetime.date(2025, 11, 6))
        assert form.cleaned_data["exchange_rate"] == rate
        assert form.cleaned_data["amount"] == expected_amount
        assert form.cleaned_data["amount_usd"] == expected_amount_usd
        assert form.cleaned_data["title"] is None
        assert form.cleaned_data["start_date"] is None
        assert form.cleaned_data["end_date"] is None

    @pytest.mark.parametrize("usd_currency", [False, True])
    def test_custom_invoice_without_exchange_rate(self, valid_opportunity, usd_currency):
        form = AutomatedPaymentInvoiceForm(
            opportunity=valid_opportunity,
            invoice_type="custom",
            data={
                "date": "2025-11-06",
                "usd_currency": usd_currency,
                "amount": 100.0,
                "description": "A mandatory description",
                "date_of_expense": "2025-11-05",
            },
            is_opportunity_pm=False,
        )
        with patch.object(ExchangeRate, "latest_exchange_rate", return_value=None) as lookup:
            assert not form.is_valid()

        lookup.assert_called_once()
        assert form.non_field_errors() == ["Exchange rate not available for selected date."]

    def test_service_delivery_invoice_snapshots_its_line_items(self, valid_opportunity):
        ExchangeRateFactory(rate_date="2020-01-01")
        cw = self._billable_work(valid_opportunity)

        form = self._form(
            valid_opportunity,
            invoice_type="service_delivery",
            data={
                "invoice_number": "INV-001",
                "amount": 120.0,
                "date": "2025-11-06",
                "title": "Consulting Services Invoice",
                # Deliberately wider than the single month that has billable work, so the
                # assertions below prove the posted window survives rather than collapsing onto
                # the month that happened to be billed.
                "start_date": "2025-09-01",
                "end_date": "2025-10-31",
                "description": "Monthly consulting services rendered.",
            },
        )

        assert form.is_valid()
        invoice = form.save()

        row = CompletedWorkInvoice.objects.get(invoice=invoice)
        assert row.completed_work_id == cw.id
        assert row.billed_count == 1
        assert row.month == datetime.date(2025, 10, 1)
        assert row.flw_amount_local == Decimal("100")
        assert row.org_amount_local == Decimal("20")

        invoice.refresh_from_db()
        assert invoice.amount == Decimal("120")  # server-computed from the frozen rows
        # The window is the NM's input and is never narrowed to the months that were billable.
        assert invoice.start_date == datetime.date(2025, 9, 1)
        assert invoice.end_date == datetime.date(2025, 10, 31)

        cw.refresh_from_db()
        assert cw.invoiced_approved_count == 1

    @pytest.mark.parametrize(
        "start_date, end_date, expected_error",
        [
            ("2025-10-01", "2025-10-31", None),
            ("2025-10-31", "2025-10-01", "End date cannot be earlier than start date."),
            ("2025-10-01", "2025-11-06", "End date must be before today."),
            ("2025-10-01", "2025-11-30", "End date must be before today."),
        ],
        ids=["completed-period", "end-before-start", "ends-today", "future-end"],
    )
    @patch("commcare_connect.opportunity.forms.invoices.localdate", return_value=datetime.date(2025, 11, 6))
    def test_service_delivery_window_must_be_a_completed_period(
        self, mock_localdate, valid_opportunity, start_date, end_date, expected_error
    ):
        ExchangeRateFactory(rate_date=datetime.date(2020, 1, 1))

        form = self._form(
            valid_opportunity,
            invoice_type="service_delivery",
            data={
                "invoice_number": "INV-WINDOW",
                "amount": 0,
                "date": "2025-11-06",
                "start_date": start_date,
                "end_date": end_date,
                "description": "Monthly consulting services rendered.",
            },
        )

        assert form.is_valid() is (expected_error is None)
        if expected_error:
            assert expected_error in str(form.errors)

    @pytest.mark.parametrize(
        "posted_amount, expect_valid",
        [(120.0, True), (100.0, False), (0, False)],
        ids=["matches", "stale-lower", "stale-zero"],
    )
    def test_service_delivery_rejects_a_total_that_no_longer_matches_the_window(
        self, valid_opportunity, posted_amount, expect_valid
    ):
        """The amount is server-filled from the preview, so a mismatch means the deliveries moved.

        Saving anyway would hand the NM an invoice for a figure they never reviewed.
        """
        ExchangeRateFactory(rate_date=datetime.date(2020, 1, 1), currency_code="USD", rate=1.0)
        self._billable_work(valid_opportunity)

        form = self._form(
            valid_opportunity,
            invoice_type="service_delivery",
            data={
                "invoice_number": "INV-001",
                "amount": posted_amount,
                "date": "2025-11-06",
                "start_date": "2025-10-01",
                "end_date": "2025-10-31",
                "description": "Monthly consulting services rendered.",
            },
        )

        assert form.is_valid() is expect_valid
        if not expect_valid:
            assert "The billable total for this period has changed since this page was loaded." in str(form.errors)
            assert not PaymentInvoice.objects.filter(invoice_number="INV-001").exists()

    @patch("commcare_connect.opportunity.forms.invoices.bill_invoice", return_value=[])
    def test_service_delivery_amount_is_never_the_posted_one(self, mock_bill_invoice, valid_opportunity):
        """The posted total is a preview artefact and must never survive onto the invoice.

        bill_invoice is patched to return [] to stand in for the delta being billed
        elsewhere between clean() and save() -- the race no validation can close. The invoice must
        then be 0 rather than the 120 that was posted, so it never claims money it has no rows for.
        """
        ExchangeRateFactory(rate_date=datetime.date(2020, 1, 1))
        self._billable_work(valid_opportunity)

        form = self._form(
            valid_opportunity,
            invoice_type="service_delivery",
            data={
                "invoice_number": "INV-STALE",
                # Matches the window at validation time, so clean() passes; the patched writer then
                # reports no delta, as if it had been billed elsewhere in between.
                "amount": 120.0,
                "date": "2025-11-06",
                "start_date": "2025-10-01",
                "end_date": "2025-10-31",
                "description": "Monthly consulting services rendered.",
            },
        )

        assert form.is_valid()
        invoice = form.save()

        invoice.refresh_from_db()
        assert invoice.amount == Decimal("0")
        assert invoice.amount_usd == Decimal("0")
        assert not invoice.work_items.exists()

    def test_readonly_form_initialization(self, valid_opportunity):
        invoice = PaymentInvoiceFactory(
            opportunity=valid_opportunity,
            service_delivery=True,
            start_date=datetime.date(2025, 10, 1),
            end_date=datetime.date(2025, 10, 31),
            date=datetime.date(2025, 10, 5),
            amount=150.50,
            invoice_number="ABC123",
        )

        form = AutomatedPaymentInvoiceForm(
            instance=invoice,
            opportunity=valid_opportunity,
            invoice_type="service_delivery",
            read_only=True,
            is_opportunity_pm=False,
        )

        for name, field in form.fields.items():
            assert field.disabled is (name not in ("description", "usd_currency")), name

        assert form.fields["start_date"].initial == "2025-10-01"
        assert form.fields["end_date"].initial == "2025-10-31"
        assert form.initial["invoice_number"] == "ABC123"
        assert form.initial["date"] == datetime.date(2025, 10, 5)
        assert form.initial["amount"] == 150.50

    def test_readonly_form_with_line_items_table(self, valid_opportunity):
        invoice = PaymentInvoiceFactory(
            opportunity=valid_opportunity,
            service_delivery=True,
            start_date=datetime.date(2025, 10, 1),
            end_date=datetime.date(2025, 10, 31),
        )

        mock_table = "MockLineItemsTable"
        form = AutomatedPaymentInvoiceForm(
            instance=invoice,
            opportunity=valid_opportunity,
            invoice_type="service_delivery",
            read_only=True,
            line_items_table=mock_table,
            late_delta_units=3,
            is_opportunity_pm=False,
        )

        assert form.line_items_table == mock_table
        assert form.fields["late_delta_units"].initial == 3
        # Derived for display, so nothing posted for it can reach cleaned_data or raise an error.
        assert form.fields["late_delta_units"].disabled is True

    @pytest.mark.parametrize(
        "read_only, late_delta_units, visibility",
        [
            pytest.param(True, 3, "visible", id="saved-with-late-deltas"),
            pytest.param(True, 0, "absent", id="saved-without-late-deltas"),
            # The create form has no count until the fetch returns, so it always renders the field
            # and lets Alpine decide whether to reveal it.
            pytest.param(False, 0, "gated", id="create-form"),
        ],
    )
    def test_late_delta_units_field_shows_only_when_there_are_late_deltas(
        self, valid_opportunity, read_only, late_delta_units, visibility
    ):
        kwargs = {}
        if read_only:
            kwargs["instance"] = PaymentInvoiceFactory(
                opportunity=valid_opportunity,
                service_delivery=True,
                start_date=datetime.date(2025, 10, 1),
                end_date=datetime.date(2025, 10, 31),
            )

        form = AutomatedPaymentInvoiceForm(
            opportunity=valid_opportunity,
            invoice_type="service_delivery",
            read_only=read_only,
            late_delta_units=late_delta_units,
            is_opportunity_pm=False,
            **kwargs,
        )

        html = render_crispy_form(form)
        assert ("id_late_delta_units" in html) is (visibility != "absent")
        assert ('x-show="lateDeltaUnits &gt; 0"' in html) is (visibility == "gated")


@pytest.mark.django_db
class TestCreateTaskForm:
    @pytest.fixture
    def task_type(self, opportunity):
        return TaskTypeFactory(app=opportunity.deliver_app)

    def test_invalid_past_date(self, opportunity, task_type):
        access = OpportunityAccessFactory(opportunity=opportunity, accepted=True, suspended=False)
        data = {
            "task": task_type.pk,
            "access": access.pk,
            "due_date": (datetime.date.today() - datetime.timedelta(days=1)).isoformat(),
        }
        form = CreateTaskForm(data, opportunity=opportunity)
        assert not form.is_valid()
        assert "due_date" in form.errors

    def test_valid_form(self, opportunity, task_type):
        access = OpportunityAccessFactory(opportunity=opportunity, accepted=True, suspended=False)
        due_date = (datetime.date.today() + datetime.timedelta(days=7)).isoformat()
        data = {
            "task": task_type.pk,
            "access": access.pk,
            "due_date": due_date,
        }
        form = CreateTaskForm(data, opportunity=opportunity)
        assert form.is_valid()
        assert form.cleaned_data["task"] == task_type
        assert form.cleaned_data["access"] == access

    @pytest.fixture
    def ocs_task_type(self, opportunity):
        return TaskTypeFactory(
            app=opportunity.deliver_app,
            mode=TaskTypeModeChoices.OCS,
            ocs_chatbot_id="bot-1",
        )

    def _task_form_data(self, task_type, access):
        return {
            "task": task_type.pk,
            "access": access.pk,
            "due_date": (datetime.date.today() + datetime.timedelta(days=7)).isoformat(),
        }

    def test_ocs_connected_reflects_account(self, opportunity, user):
        assert CreateTaskForm(opportunity=opportunity, user=user).ocs_connected is False
        SocialAccount.objects.create(user=user, provider="ocs", uid="uid-ocs")
        assert CreateTaskForm(opportunity=opportunity, user=user).ocs_connected is True

    def test_ocs_task_rejected_when_user_not_connected(self, opportunity, ocs_task_type, user):
        access = OpportunityAccessFactory(opportunity=opportunity, accepted=True, suspended=False)
        form = CreateTaskForm(self._task_form_data(ocs_task_type, access), opportunity=opportunity, user=user)
        assert not form.is_valid()
        assert form.non_field_errors()

    def test_ocs_task_allowed_when_user_connected(self, opportunity, ocs_task_type, user):
        SocialAccount.objects.create(user=user, provider="ocs", uid="uid-ocs")
        access = OpportunityAccessFactory(opportunity=opportunity, accepted=True, suspended=False)
        form = CreateTaskForm(self._task_form_data(ocs_task_type, access), opportunity=opportunity, user=user)
        assert form.is_valid()

    def test_non_ocs_task_unaffected_when_user_not_connected(self, opportunity, task_type, user):
        access = OpportunityAccessFactory(opportunity=opportunity, accepted=True, suspended=False)
        form = CreateTaskForm(self._task_form_data(task_type, access), opportunity=opportunity, user=user)
        assert form.is_valid()

    def test_selected_task_is_ocs_restored_on_bound_form(self, opportunity, ocs_task_type, task_type, user):
        """A re-rendered (validation-error) modal must know an OCS task is selected so the connect
        prompt stays visible and Save stays disabled."""
        access = OpportunityAccessFactory(opportunity=opportunity, accepted=True, suspended=False)

        unbound = CreateTaskForm(opportunity=opportunity, user=user)
        assert unbound.selected_task_is_ocs is False

        ocs_bound = CreateTaskForm(self._task_form_data(ocs_task_type, access), opportunity=opportunity, user=user)
        assert ocs_bound.selected_task_is_ocs is True

        relearn_bound = CreateTaskForm(self._task_form_data(task_type, access), opportunity=opportunity, user=user)
        assert relearn_bound.selected_task_is_ocs is False

    @pytest.mark.parametrize(
        "task_status, provide_access, in_queryset",
        [
            (AssignedTaskStatus.ASSIGNED, True, False),
            (AssignedTaskStatus.COMPLETED, True, True),
            (AssignedTaskStatus.ASSIGNED, False, True),
        ],
        ids=["assigned-excluded", "completed-included", "no-access-unfiltered"],
    )
    def test_task_queryset_filtering(self, opportunity, task_type, task_status, provide_access, in_queryset):
        access = OpportunityAccessFactory(opportunity=opportunity, accepted=True, suspended=False)
        if task_status is not None:
            AssignedTaskFactory(task_type=task_type, opportunity_access=access, status=task_status)
        task_queryset = (
            CreateTaskForm(opportunity=opportunity, access=access if provide_access else None).fields["task"].queryset
        )
        assert (task_type in task_queryset) == in_queryset

    def test_task_queryset_excludes_only_assigned_to_worker(self, opportunity, task_type):
        """Worker B's completed tasks should not hide a task type when another worker currently has it assigned."""
        worker_b_access = OpportunityAccessFactory(opportunity=opportunity, accepted=True, suspended=False)
        worker_a_access = OpportunityAccessFactory(opportunity=opportunity, accepted=True, suspended=False)
        AssignedTaskFactory(
            task_type=task_type, opportunity_access=worker_b_access, status=AssignedTaskStatus.COMPLETED
        )
        AssignedTaskFactory(
            task_type=task_type, opportunity_access=worker_a_access, status=AssignedTaskStatus.ASSIGNED
        )

        task_queryset = CreateTaskForm(opportunity=opportunity, access=worker_b_access).fields["task"].queryset
        assert task_type in task_queryset

    def test_flw_queryset_filtering(self, opportunity):
        active = OpportunityAccessFactory(opportunity=opportunity, accepted=True, suspended=False)
        unaccepted = OpportunityAccessFactory(opportunity=opportunity, accepted=False, suspended=False)
        suspended = OpportunityAccessFactory(opportunity=opportunity, accepted=True, suspended=True)

        flw_queryset = CreateTaskForm(opportunity=opportunity).fields["access"].queryset

        assert active in flw_queryset
        assert unaccepted not in flw_queryset
        assert suspended not in flw_queryset


@pytest.mark.django_db
class TestTaskDueDateUsesActiveTimezone:
    """Both task forms must treat "today" as the date in Django's active timezone, not the
    server process's local date. Each case freezes time near midnight with the process clock
    in a zone whose calendar date differs from the active timezone's."""

    @pytest.fixture(
        params=[
            # Process clock (what date.today() reads), active Django timezone, today in the active timezone.
            (datetime.datetime(2026, 3, 10, 23, 30, tzinfo=ZoneInfo("America/New_York")), "UTC", "2026-03-11"),
            (datetime.datetime(2026, 3, 11, 0, 30, tzinfo=ZoneInfo("Asia/Tokyo")), "UTC", "2026-03-10"),
            (datetime.datetime(2026, 3, 10, 23, 30, tzinfo=ZoneInfo("UTC")), "Asia/Kolkata", "2026-03-11"),
        ],
        ids=["server-behind-utc", "server-ahead-of-utc", "active-tz-ahead-of-server"],
    )
    def frozen_today(self, request):
        process_now, active_tz, today = request.param
        with time_machine.travel(process_now, tick=False), timezone.override(active_tz):
            yield datetime.date.fromisoformat(today)

    @pytest.fixture(params=["create", "edit"])
    def make_form(self, request, opportunity):
        access = OpportunityAccessFactory(opportunity=opportunity, accepted=True, suspended=False)
        task_type = TaskTypeFactory(app=opportunity.deliver_app)
        if request.param == "create":
            return lambda data=None: CreateTaskForm(
                data and {"task": task_type.pk, "access": access.pk, **data}, opportunity=opportunity
            )
        assigned_task = AssignedTaskFactory(
            task_type=task_type, opportunity_access=access, due_date=datetime.date(2026, 4, 1)
        )
        return lambda data=None: EditAssignedTaskForm(data, instance=assigned_task)

    def test_date_input_min_is_active_timezone_today(self, frozen_today, make_form):
        assert make_form().fields["due_date"].widget.attrs["min"] == frozen_today.isoformat()

    @pytest.mark.parametrize("days_from_today, valid", [(0, True), (-1, False)], ids=["today", "yesterday"])
    def test_due_date_validated_against_active_timezone_today(self, frozen_today, make_form, days_from_today, valid):
        due_date = frozen_today + datetime.timedelta(days=days_from_today)
        form = make_form({"due_date": due_date.isoformat()})
        assert form.is_valid() is valid
        if not valid:
            assert form.errors["due_date"] == ["Due date cannot be in the past."]


@pytest.mark.django_db
def test_invite_form_rejects_ended_opportunity():
    opportunity = OpportunityFactory(end_date=datetime.date.today() - datetime.timedelta(days=1))
    form = OpportunityUserInviteForm(
        data={"users": "+15555555555"},
        opportunity=opportunity,
    )
    assert not form.is_valid()
    assert "This opportunity has ended. You cannot invite more workers." in str(form.errors["users"])


@pytest.mark.django_db
class TestAddTaskTypeForm:
    @pytest.fixture
    def task_units(self):
        return [
            TaskUnit(id="task_1", name="Task One", description="Desc one"),
            TaskUnit(id="task_2", name="Task Two", description="Desc two"),
            TaskUnit(id="task_3", name="Task Three", description="Desc three"),
        ]

    def test_task_unit_choices_populated(self, opportunity, task_units):
        with patch(
            "commcare_connect.opportunity.forms.assigned_tasks.get_task_units_for_app", return_value=task_units
        ):
            form = AddTaskTypeForm(opportunity=opportunity)
        choices = form.fields["task_unit_id"].choices
        assert choices[0] == ("", "Select a task unit")
        assert ("task_1", "Task One") in choices
        assert ("task_2", "Task Two") in choices

    def test_already_used_slugs_excluded(self, opportunity, task_units):
        TaskTypeFactory(app=opportunity.deliver_app, slug="task_1")
        with patch(
            "commcare_connect.opportunity.forms.assigned_tasks.get_task_units_for_app", return_value=task_units
        ):
            form = AddTaskTypeForm(opportunity=opportunity)
        choice_ids = [c[0] for c in form.fields["task_unit_id"].choices]
        assert "task_1" not in choice_ids
        assert "task_2" in choice_ids
        assert "task_3" in choice_ids

    def test_valid_form(self, opportunity, task_units):
        with patch(
            "commcare_connect.opportunity.forms.assigned_tasks.get_task_units_for_app", return_value=task_units
        ):
            form = AddTaskTypeForm(
                data={
                    "task_unit_id": "task_1",
                    "name": "My Task",
                    "description": "A description",
                    "case_property": "some_property",
                },
                opportunity=opportunity,
            )
        assert form.is_valid(), form.errors

    def test_missing_required_fields(self, opportunity, task_units):
        with patch(
            "commcare_connect.opportunity.forms.assigned_tasks.get_task_units_for_app", return_value=task_units
        ):
            form = AddTaskTypeForm(data={}, opportunity=opportunity)
        assert not form.is_valid()
        assert "task_unit_id" in form.errors
        assert "name" in form.errors
        assert "description" in form.errors

    def test_save_sets_slug_and_app(self, opportunity, task_units):
        with patch(
            "commcare_connect.opportunity.forms.assigned_tasks.get_task_units_for_app", return_value=task_units
        ):
            form = AddTaskTypeForm(
                data={
                    "task_unit_id": "task_1",
                    "name": "My Task",
                    "description": "A description",
                },
                opportunity=opportunity,
            )
        assert form.is_valid(), form.errors
        task_type = form.save()
        assert task_type.slug == "task_1"
        assert task_type.app == opportunity.deliver_app
        assert task_type.opportunity == opportunity

    def test_ocs_mode_requires_chatbot(self, opportunity, task_units):
        with patch(
            "commcare_connect.opportunity.forms.assigned_tasks.get_task_units_for_app", return_value=task_units
        ):
            form = AddTaskTypeForm(
                data={"mode": "ocs", "name": "Chat task", "description": "desc"},
                opportunity=opportunity,
            )
        assert not form.is_valid()
        assert "Please select a chatbot." in form.non_field_errors()

    def test_ocs_mode_ignores_missing_task_unit(self, opportunity, task_units):
        with patch(
            "commcare_connect.opportunity.forms.assigned_tasks.get_task_units_for_app", return_value=task_units
        ):
            form = AddTaskTypeForm(
                data={"mode": "ocs", "ocs_chatbot_id": "bot-123", "name": "Chat task", "description": "desc"},
                opportunity=opportunity,
            )
        assert form.is_valid(), form.errors
        assert "task_unit_id" not in form.errors

    def test_ocs_mode_save_sets_slug_and_clears_case_property(self, opportunity, task_units):
        with patch(
            "commcare_connect.opportunity.forms.assigned_tasks.get_task_units_for_app", return_value=task_units
        ):
            form = AddTaskTypeForm(
                data={
                    "mode": "ocs",
                    "ocs_chatbot_id": "bot-123",
                    "name": "Chat task",
                    "description": "desc",
                    "case_property": "ignored",
                },
                opportunity=opportunity,
            )
            assert form.is_valid(), form.errors
            task_type = form.save()
        assert task_type.mode == "ocs"
        assert task_type.slug == "bot-123"
        assert task_type.ocs_chatbot_id == "bot-123"
        assert task_type.case_property is None
        assert task_type.app == opportunity.deliver_app

    def test_ocs_mode_duplicate_chatbot_rejected(self, opportunity, task_units):
        TaskTypeFactory(app=opportunity.deliver_app, slug="bot-123")
        with patch(
            "commcare_connect.opportunity.forms.assigned_tasks.get_task_units_for_app", return_value=task_units
        ):
            form = AddTaskTypeForm(
                data={"mode": "ocs", "ocs_chatbot_id": "bot-123", "name": "Chat task", "description": "desc"},
                opportunity=opportunity,
            )
        assert not form.is_valid()
        assert "A task type for this chatbot already exists." in form.non_field_errors()

    def test_relearn_mode_still_valid_and_default(self, opportunity, task_units):
        with patch(
            "commcare_connect.opportunity.forms.assigned_tasks.get_task_units_for_app", return_value=task_units
        ):
            form = AddTaskTypeForm(
                data={"task_unit_id": "task_1", "name": "My Task", "description": "desc"},
                opportunity=opportunity,
            )
            assert form.is_valid(), form.errors
            task_type = form.save()
        assert task_type.mode == "relearn"
        assert task_type.slug == "task_1"


@pytest.mark.django_db
class TestEditTaskTypeForm:
    def test_updates_name_and_description(self, opportunity):
        task_type = TaskTypeFactory(app=opportunity.deliver_app, name="Old Name", description="Old Desc")
        form = EditTaskTypeForm(
            data={"name": "New Name", "description": "New Desc"},
            instance=task_type,
        )
        assert form.is_valid(), form.errors
        saved = form.save()
        assert saved.name == "New Name"
        assert saved.description == "New Desc"

    def test_requires_name(self, opportunity):
        task_type = TaskTypeFactory(app=opportunity.deliver_app)
        form = EditTaskTypeForm(
            data={"name": "", "description": "Desc"},
            instance=task_type,
        )
        assert not form.is_valid()
        assert "name" in form.errors

    def test_archive_sets_archived(self, opportunity):
        task_type = TaskTypeFactory(app=opportunity.deliver_app)
        assert task_type.archived is None
        form = EditTaskTypeForm(
            data={"name": task_type.name, "description": task_type.description, "is_archived": True},
            instance=task_type,
        )
        assert form.is_valid(), form.errors
        saved = form.save()
        assert saved.archived is not None

    def test_unarchive_clears_archived(self, opportunity):
        task_type = TaskTypeFactory(app=opportunity.deliver_app, archived=now())
        form = EditTaskTypeForm(
            data={"name": task_type.name, "description": task_type.description},
            instance=task_type,
        )
        assert form.is_valid(), form.errors
        saved = form.save()
        assert saved.archived is None

    def test_archive_preserves_existing_timestamp(self, opportunity):
        original_time = now()
        task_type = TaskTypeFactory(app=opportunity.deliver_app, archived=original_time)
        form = EditTaskTypeForm(
            data={"name": task_type.name, "description": task_type.description, "is_archived": True},
            instance=task_type,
        )
        assert form.is_valid(), form.errors
        saved = form.save()
        assert saved.archived == original_time

    def test_updates_case_property(self, opportunity):
        task_type = TaskTypeFactory(app=opportunity.deliver_app, case_property="wrong_prop")
        form = EditTaskTypeForm(
            data={
                "name": task_type.name,
                "description": task_type.description,
                "case_property": "correct_prop",
            },
            instance=task_type,
        )
        assert form.is_valid(), form.errors
        saved = form.save()
        assert saved.case_property == "correct_prop"

    @pytest.mark.parametrize("initial_case_property", ["original_prop", None])
    def test_case_property_is_optional(self, opportunity, initial_case_property):
        task_type = TaskTypeFactory(app=opportunity.deliver_app, case_property=initial_case_property)
        form = EditTaskTypeForm(
            data={"name": task_type.name, "description": task_type.description, "case_property": ""},
            instance=task_type,
        )
        assert form.is_valid(), form.errors
        saved = form.save()
        assert not saved.case_property

    @pytest.mark.parametrize(
        "status, disabled",
        [
            pytest.param(AssignedTaskStatus.ASSIGNED, True, id="assigned"),
            pytest.param(AssignedTaskStatus.COMPLETED, True, id="completed"),
            pytest.param(None, False, id="no_assigned_tasks"),
        ],
    )
    def test_case_property_disabled_only_when_task_assigned(self, opportunity, status, disabled):
        task_type = TaskTypeFactory(app=opportunity.deliver_app, case_property="original_prop")
        if status:
            AssignedTaskFactory(task_type=task_type, status=status)
        form = EditTaskTypeForm(instance=task_type)
        assert form.fields["case_property"].disabled is disabled
        assert bool(form.fields["case_property"].help_text) is disabled

    @pytest.mark.parametrize("status", [AssignedTaskStatus.ASSIGNED, AssignedTaskStatus.COMPLETED])
    def test_case_property_change_ignored_when_task_assigned(self, opportunity, status):
        task_type = TaskTypeFactory(app=opportunity.deliver_app, case_property="original_prop")
        AssignedTaskFactory(task_type=task_type, status=status)
        form = EditTaskTypeForm(
            data={"name": "New Name", "description": "New Desc", "case_property": "hacked_prop"},
            instance=task_type,
        )
        assert form.is_valid(), form.errors
        saved = form.save()
        assert saved.case_property == "original_prop"
        assert saved.name == "New Name"

    def test_case_property_editable_when_other_task_type_assigned(self, opportunity):
        task_type = TaskTypeFactory(app=opportunity.deliver_app, case_property="original_prop")
        AssignedTaskFactory(task_type=TaskTypeFactory(app=opportunity.deliver_app))
        form = EditTaskTypeForm(
            data={"name": task_type.name, "description": task_type.description, "case_property": "correct_prop"},
            instance=task_type,
        )
        assert form.is_valid(), form.errors
        assert form.save().case_property == "correct_prop"

    def test_excludes_slug(self, opportunity):
        task_type = TaskTypeFactory(app=opportunity.deliver_app, slug="original-slug")
        form = EditTaskTypeForm(
            data={"name": "New Name", "description": "New Desc", "slug": "hacked-slug"},
            instance=task_type,
        )
        assert form.is_valid(), form.errors
        saved = form.save()
        assert saved.slug == "original-slug"


def _days_from_today(days):
    return None if days is None else now().date() + datetime.timedelta(days=days)


@pytest.mark.django_db
class TestPaymentUnitFormBudgetValidation:
    """The per-user delivery limit is allocated from a shared budget pool per payment unit.

    Adding or enlarging a payment unit lowers the derived ``budgeted_workers``; if it drops
    below the count of workers who have already claimed, some workers silently receive a
    reduced limit (or none). ``PaymentUnitForm`` must reject such changes.
    """

    @pytest.mark.parametrize(
        "num_existing, total_budget, num_claimants, edit_existing, new_max_total, expect_valid",
        [
            # Budget covers 3 users with only the existing unit; adding a second unit needs double.
            pytest.param(1, 1500, 3, False, 100, False, id="reject_new_over_budget"),
            pytest.param(1, 3000, 3, False, 100, True, id="accept_new_within_budget"),
            # Budget that would fail with claimants, proving the no-claimants early return fires.
            pytest.param(1, 1500, 0, False, 100, True, id="skip_when_no_claimants"),
            # Doubling an existing unit's max_total pushes budgeted_workers below the 3 claimants.
            pytest.param(2, 3000, 3, True, 200, False, id="reject_enlarge_over_budget"),
        ],
    )
    def test_budget_validation(
        self, opportunity, num_existing, total_budget, num_claimants, edit_existing, new_max_total, expect_valid
    ):
        units = PaymentUnitFactory.create_batch(
            num_existing, opportunity=opportunity, max_total=100, amount=5, org_amount=0
        )
        opportunity.total_budget = total_budget
        opportunity.save()
        OpportunityClaimFactory.create_batch(
            num_claimants, opportunity_access__opportunity=opportunity, opportunity_access__accepted=True
        )

        instance = units[0] if edit_existing else None
        form = _payment_unit_form(opportunity, {"max_total": new_max_total}, instance=instance)

        assert form.is_valid() == expect_valid
        if not expect_valid:
            assert any("budget cannot give the full limit" in e for e in form.non_field_errors())

    @pytest.mark.parametrize(
        "edit_existing, total_budget, expect_valid",
        [
            # The unit's row says 20 per delivery, but the check prices the entered 5: 100 × 5 × 3 = 1500
            pytest.param(True, 1500, True, id="entered-pay-wins-over-the-row"),
            # The existing unit's row says 10, not its field's 5: 100 × (5 + 10) × 3 = 4500 needed
            pytest.param(False, 3000, False, id="existing-units-priced-from-their-row"),
        ],
    )
    def test_budget_validation_reads_the_pay_rate_history(
        self, opportunity, edit_existing, total_budget, expect_valid
    ):
        unit = PaymentUnitFactory(opportunity=opportunity, max_total=100, amount=5, org_amount=0)
        unit.pay_rates.update(flw_amount=20 if edit_existing else 10)
        opportunity.total_budget = total_budget
        opportunity.save()
        OpportunityClaimFactory.create_batch(
            3, opportunity_access__opportunity=opportunity, opportunity_access__accepted=True
        )

        form = _payment_unit_form(opportunity, {"max_total": 100}, instance=unit if edit_existing else None)

        assert form.is_valid() == expect_valid


@pytest.mark.django_db
def test_payment_unit_form_starts_from_the_active_pay_rate(opportunity):
    unit = PaymentUnitFactory(opportunity=opportunity, amount=4, org_amount=1)
    unit.pay_rates.update(flw_amount=7, org_amount=3)

    form = _payment_unit_form(opportunity, instance=unit)

    assert (form.initial["amount"], form.initial["org_amount"]) == (7, 3)


def _payment_unit_form(opportunity, data=None, instance=None, deliver_units=None):
    deliver_units = deliver_units or [DeliverUnitFactory(app=opportunity.deliver_app, payment_unit=None)]
    if data is not None:
        data = {
            "name": "Bonus",
            "description": "Bonus payment unit",
            "amount": 5,
            "org_amount": 0,
            "max_total": 10,
            "max_daily": 5,
            "required_deliver_units": [str(deliver_units[0].id)],
            **data,
        }
    return PaymentUnitForm(
        data=data,
        deliver_units=deliver_units,
        payment_units=[],
        org_slug=opportunity.organization.slug,
        opportunity=opportunity,
        instance=instance,
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "display_name, expect_valid",
    [
        pytest.param("", True, id="blank"),
        pytest.param("Household visit", True, id="set"),
        pytest.param("x" * 30, True, id="max_length"),
        pytest.param("x" * 31, False, id="too_long"),
    ],
)
def test_payment_unit_form_display_name(opportunity, display_name, expect_valid):
    form = _payment_unit_form(opportunity, {"display_name": display_name})

    assert form.is_valid() == expect_valid, form.errors
    if expect_valid:
        assert form.instance.display_name == display_name


@pytest.mark.django_db
@pytest.mark.parametrize(
    "initial, submitted, selected, expected",
    [
        pytest.param("", "", True, "", id="blank"),
        pytest.param("", "ANC visit", True, "ANC visit", id="set"),
        pytest.param("ANC visit", "", True, "", id="cleared"),
        # An unticked deliver unit's input is disabled, so the browser submits nothing for it
        pytest.param("ANC visit", None, False, "ANC visit", id="unselected_keeps_name"),
        pytest.param("", "x" * 31, True, None, id="too_long"),
    ],
)
def test_payment_unit_form_deliver_unit_display_name(opportunity, initial, submitted, selected, expected):
    deliver_unit = DeliverUnitFactory(app=opportunity.deliver_app, payment_unit=None, display_name=initial)
    other_deliver_unit = DeliverUnitFactory(app=opportunity.deliver_app, payment_unit=None)
    field = f"deliver_unit_display_name_{deliver_unit.pk}"
    data = {"required_deliver_units": [str((deliver_unit if selected else other_deliver_unit).id)]}
    if submitted is not None:
        data[field] = submitted
    form = _payment_unit_form(opportunity, data, deliver_units=[deliver_unit, other_deliver_unit])

    assert form.fields[field].initial == initial
    rows = form.fields["required_deliver_units"].deliver_unit_rows
    assert [row["selected"] for row in rows] == [selected, not selected]
    assert form.is_valid() == (expected is not None), form.errors
    if expected is not None:
        form.instance.opportunity = opportunity
        form.save()
        deliver_unit.refresh_from_db()
        assert deliver_unit.display_name == expected
        assert deliver_unit.payment_unit is None


@pytest.mark.django_db
class TestPaymentUnitFormDates:
    @pytest.mark.parametrize("edit", [False, True])
    @pytest.mark.parametrize(
        "opp_end, unit_start, unit_end, error_field",
        [
            (30, None, None, None),
            (30, 0, 30, None),
            (30, -1, None, "start_date"),
            (30, None, 31, "end_date"),
            (30, None, -1, "end_date"),  # no start date: it starts with the opportunity, after this end
            (30, 31, None, "start_date"),  # no end date: it ends with the opportunity, before this start
            (None, None, 100, None),  # opportunity with no end date
        ],
    )
    def test_dates_within_opportunity(self, opportunity, edit, opp_end, unit_start, unit_end, error_field):
        opportunity.start_date = _days_from_today(0)
        opportunity.end_date = _days_from_today(opp_end)
        opportunity.save()
        instance = PaymentUnitFactory(opportunity=opportunity) if edit else None

        form = _payment_unit_form(
            opportunity,
            {"start_date": _days_from_today(unit_start) or "", "end_date": _days_from_today(unit_end) or ""},
            instance=instance,
        )

        assert form.is_valid() is (error_field is None), form.errors
        if error_field:
            # Editing a unit's start into the past fails its own rule first, which is all that's shown
            expected = "in the past" if edit and unit_start == -1 else "opportunity's"
            assert expected in form.errors[error_field][0]

    def test_unchanged_dates_outside_opportunity_still_save(self, opportunity):
        opportunity.start_date = _days_from_today(0)
        opportunity.end_date = _days_from_today(30)
        opportunity.save()
        # Made before units had to sit inside their opportunity's dates
        unit = PaymentUnitFactory(
            opportunity=opportunity, start_date=_days_from_today(-5), end_date=_days_from_today(40)
        )

        form = _payment_unit_form(
            opportunity, {"start_date": unit.start_date, "end_date": unit.end_date}, instance=unit
        )

        assert form.is_valid(), form.errors


@pytest.mark.django_db
class TestPaymentUnitStartDate:
    @pytest.fixture
    def opportunity(self, opportunity):
        opportunity.start_date = _days_from_today(-10)
        opportunity.end_date = _days_from_today(60)
        opportunity.save()
        return opportunity

    def _unit(self, opportunity, start, visit_status=None):
        unit = PaymentUnitFactory(opportunity=opportunity, start_date=_days_from_today(start))
        if visit_status:
            UserVisitFactory(
                opportunity=opportunity,
                deliver_unit=DeliverUnitFactory(payment_unit=unit),
                status=visit_status,
                completed_work=None,
            )
        return unit

    def _form(self, unit, new_start, **kwargs):
        start_date = _days_from_today(new_start)
        return _payment_unit_form(unit.opportunity, {"start_date": start_date or "", **kwargs}, instance=unit)

    def _assert_result(self, form, error):
        assert form.is_valid() is (error is None), form.errors
        if error:
            assert error in form.errors["start_date"][0]

    # The unit starts in 5 days, so any visit it has is trial
    @pytest.mark.parametrize(
        "has_visit, new_start, error",
        [
            (False, 15, None),
            (False, 1, None),
            (False, 0, None),
            (True, 0, None),  # trial visits never change, so they don't block today
            (False, -2, "in the past"),
            (True, 15, None),  # not started: trial visits only
            (False, None, "can't be cleared"),
        ],
    )
    def test_start_date_change(self, opportunity, has_visit, new_start, error):
        unit = self._unit(opportunity, 5, VisitValidationStatus.trial if has_visit else None)
        self._assert_result(self._form(unit, new_start), error)

    @pytest.mark.parametrize("visit_status", [VisitValidationStatus.approved, VisitValidationStatus.over_limit])
    def test_started_unit_start_date_locked(self, opportunity, visit_status):
        unit = self._unit(opportunity, -2, visit_status)
        form = self._form(unit, 8)

        assert form.fields["start_date"].disabled
        assert "already has visits" in form.fields["start_date"].help_text
        assert "min" not in form.fields["start_date"].widget.attrs
        self._assert_result(form, None)
        assert form.cleaned_data["start_date"] == _days_from_today(-2)

    # The opportunity runs from 10 days ago to 60 days from now
    @pytest.mark.parametrize(
        "edit, visit_status, opp_end, expected_start_min",
        [
            (False, None, 60, -10),  # a new unit isn't held to today or later
            (True, None, 60, 0),
            (True, VisitValidationStatus.trial, 60, 0),
            (True, None, None, 0),
        ],
    )
    def test_date_limits(self, opportunity, edit, visit_status, opp_end, expected_start_min):
        opportunity.end_date = _days_from_today(opp_end)
        opportunity.save()
        unit = self._unit(opportunity, 5, visit_status) if edit else None

        form = _payment_unit_form(opportunity, {}, instance=unit)

        start_attrs, end_attrs = form.fields["start_date"].widget.attrs, form.fields["end_date"].widget.attrs
        latest = str(opportunity.end_date) if opp_end else None
        assert start_attrs["min"] == str(_days_from_today(expected_start_min))
        assert start_attrs.get("max") == end_attrs.get("max") == latest
        assert end_attrs["min"] == str(opportunity.start_date)
        range_text = "Within the opportunity's dates:" if opp_end else "From the opportunity's start date:"
        assert form.fields["start_date"].help_text.startswith(range_text)
        assert form.fields["end_date"].help_text.startswith(range_text)

    # A saved date the server would still accept has to stay in range, or the browser won't submit the form
    @pytest.mark.parametrize(
        "unit_dates, expected_start_min, expected_end_max",
        [
            ((-2, None), -2, 60),  # started, with no payable visits
            ((-15, 70), -15, 70),  # saved before units had to sit inside their opportunity's dates
        ],
    )
    def test_saved_dates_stay_in_range(self, opportunity, unit_dates, expected_start_min, expected_end_max):
        start_date, end_date = map(_days_from_today, unit_dates)
        unit = PaymentUnitFactory(opportunity=opportunity, start_date=start_date, end_date=end_date)

        form = _payment_unit_form(opportunity, {}, instance=unit)

        assert form.fields["start_date"].widget.attrs["min"] == str(_days_from_today(expected_start_min))
        assert form.fields["end_date"].widget.attrs["max"] == str(_days_from_today(expected_end_max))

    @pytest.mark.parametrize("visit_status", [None, VisitValidationStatus.trial])
    def test_started_unit_without_payable_visits_can_move(self, opportunity, visit_status):
        unit = self._unit(opportunity, -2, visit_status)
        form = self._form(unit, 8)

        assert not form.fields["start_date"].disabled
        self._assert_result(form, None)

    def test_started_unit_other_fields_save(self, opportunity):
        unit = self._unit(opportunity, -2, VisitValidationStatus.approved)
        self._assert_result(self._form(unit, -2, name="Renamed"), None)


@pytest.mark.django_db
def test_payment_unit_form_rejects_deliver_unit_both_required_and_optional(opportunity):
    deliver_unit = DeliverUnitFactory(app=opportunity.deliver_app, payment_unit=None)

    form = _payment_unit_form(
        opportunity,
        {"required_deliver_units": [str(deliver_unit.id)], "optional_deliver_units": [str(deliver_unit.id)]},
        deliver_units=[deliver_unit],
    )

    assert not form.is_valid()
    assert form.errors["optional_deliver_units"] == ["A deliver unit cannot be both required and optional."]


@pytest.mark.django_db
class TestPaymentUnitFormDailyLimit:
    @override_switch(OPTIONAL_DAILY_LIMIT, active=False)
    def test_daily_limit_required_when_switch_off(self, opportunity):
        form = _payment_unit_form(opportunity, {"max_daily": "", "no_daily_limit": "on"})

        assert "no_daily_limit" not in form.fields
        assert not form.is_valid()
        assert form.errors["max_daily"] == ["This field is required."]

    @override_switch(OPTIONAL_DAILY_LIMIT, active=True)
    @pytest.mark.parametrize(
        "data, expected_max_daily",
        [
            pytest.param({"max_daily": 5}, 5, id="daily_limit"),
            pytest.param({"max_daily": "", "no_daily_limit": "on"}, None, id="no_daily_limit"),
            pytest.param({"max_daily": 5, "no_daily_limit": "on"}, None, id="checkbox_overrides_value"),
        ],
    )
    def test_valid_daily_limit_when_switch_on(self, opportunity, data, expected_max_daily):
        form = _payment_unit_form(opportunity, data)

        assert form.is_valid(), form.errors
        assert form.instance.max_daily == expected_max_daily

    @override_switch(OPTIONAL_DAILY_LIMIT, active=True)
    @pytest.mark.parametrize(
        "data, expected_error",
        [
            pytest.param(
                {"max_daily": ""},
                "Enter a daily limit or mark this payment unit as having no daily limit.",
                id="blank_and_unchecked",
            ),
            pytest.param({"max_daily": 0}, "Ensure this value is greater than or equal to 1.", id="below_one"),
        ],
    )
    def test_invalid_daily_limit_when_switch_on(self, opportunity, data, expected_error):
        form = _payment_unit_form(opportunity, data)

        assert not form.is_valid()
        assert form.errors["max_daily"] == [expected_error]

    @override_switch(OPTIONAL_DAILY_LIMIT, active=True)
    @pytest.mark.parametrize("max_daily, expected_initial", [(None, True), (5, False)])
    def test_no_daily_limit_initial_for_existing_unit(self, opportunity, max_daily, expected_initial):
        unit = PaymentUnitFactory(opportunity=opportunity, max_daily=max_daily, max_total=10)

        form = _payment_unit_form(opportunity, instance=unit)

        assert form.fields["no_daily_limit"].initial is expected_initial


@pytest.fixture
def switch_enable_program_access_redesign_enabled():
    cache.clear()
    with override_switch(ENABLE_PROGRAM_ACCESS_REDESIGN, active=True):
        yield
    cache.clear()


@pytest.mark.django_db
class TestSupervisingOrganizations:
    def test_includes_program_organization(self, opportunity):
        assert opportunity.program.organization in eligible_supervising_organizations(opportunity.program)

    def test_includes_funder(self, opportunity, funder_org):
        program = opportunity.program
        program.funder = funder_org
        program.save()

        assert funder_org in eligible_supervising_organizations(program)

    @pytest.mark.parametrize(
        "status, eligible",
        [
            (ProgramApplicationStatus.ACCEPTED, True),
            (ProgramApplicationStatus.INVITED, False),
            (ProgramApplicationStatus.APPLIED, False),
            (ProgramApplicationStatus.REJECTED, False),
            (ProgramApplicationStatus.DECLINED, False),
        ],
    )
    def test_applicant_is_eligible_only_when_accepted(self, opportunity, status, eligible):
        applicant = OrganizationFactory()
        ProgramApplicationFactory(organization=applicant, program=opportunity.program, status=status)

        assert (applicant in eligible_supervising_organizations(opportunity.program)) is eligible

    def test_excludes_unrelated_organization(self, opportunity):
        assert OrganizationFactory() not in eligible_supervising_organizations(opportunity.program)

    def test_program_without_funder_does_not_error(self, opportunity):
        program = opportunity.program
        program.funder = None
        program.save()

        assert program.organization in eligible_supervising_organizations(program)

    def test_results_are_distinct(self, opportunity):
        """An eligible organization is listed once even if it applied to other programs.

        The accepted-application join is not scoped to this program, so every application row
        the organization has satisfies the program-organization branch of the query and would
        return it once per row.
        """
        program_organization = opportunity.program.organization
        for _unused in range(2):
            ProgramApplicationFactory(
                organization=program_organization,
                program=ProgramFactory(organization=program_organization),
                status=ProgramApplicationStatus.ACCEPTED,
            )

        ids = [org.id for org in eligible_supervising_organizations(opportunity.program)]

        assert ids.count(program_organization.id) == 1
        assert len(ids) == len(set(ids))


@pytest.mark.usefixtures("hq_grants_app_access")
class SupervisingOrganizationFormTestBase(OpportunityInitFormTestBase):
    """Shared form-data builders for the supervising organization tests."""

    def _form_data(self, opportunity, include_locked_fields=True, **overrides):
        """Build a valid payload.

        `include_locked_fields` must be False once Connect Workers have joined: the form
        rejects submissions that carry the app and HQ fields it has locked.
        """
        learn_app = opportunity.learn_app
        deliver_app = opportunity.deliver_app
        data = {
            "name": "Brand new opportunity",
            "description": "Description",
            "short_description": "Short",
            "learn_app_description": "Learn description",
            "learn_app_passing_score": 70,
            "organization": opportunity.organization.pk,
        }
        if include_locked_fields:
            data.update(
                {
                    "hq_server": opportunity.hq_server.id,
                    "api_key": str(opportunity.api_key.id),
                    "learn_app_domain": learn_app.cc_domain,
                    "learn_app": json.dumps({"id": learn_app.cc_app_id, "name": learn_app.name}),
                    "deliver_app_domain": deliver_app.cc_domain,
                    "deliver_app": json.dumps({"id": deliver_app.cc_app_id, "name": deliver_app.name}),
                }
            )
        data.update(overrides)
        return data

    def _create_form(self, opportunity, **overrides):
        return OpportunityInitForm(data=self._form_data(opportunity, **overrides), **self._form_kwargs(opportunity))

    def _update_form(self, opportunity, include_locked_fields=True, **overrides):
        return OpportunityInitUpdateForm(
            data=self._form_data(
                opportunity,
                include_locked_fields=include_locked_fields,
                name=opportunity.name,
                **overrides,
            ),
            instance=opportunity,
            **self._form_kwargs(opportunity),
        )


@pytest.mark.django_db
@pytest.mark.usefixtures("switch_enable_program_access_redesign_enabled")
class TestSupervisingOrganizationEnabled(SupervisingOrganizationFormTestBase):
    def test_initial_is_program_organization_on_create(self, opportunity):
        form = OpportunityInitForm(
            user=opportunity.api_key.user,
            org_slug=opportunity.organization.slug,
            program=opportunity.program,
        )

        assert "supervising_organization" in form.fields
        assert form.fields["supervising_organization"].initial == opportunity.program.organization

    def test_ineligible_organization_is_rejected(self, opportunity):
        form = self._create_form(opportunity, supervising_organization=OrganizationFactory().pk)

        assert not form.is_valid()
        assert "supervising_organization" in form.errors

    def test_supervisor_does_not_replace_the_delivering_organization(self, opportunity):
        form = self._create_form(opportunity, supervising_organization=opportunity.program.organization_id)

        assert form.is_valid(), form.errors
        new_opportunity = form.save()

        assert new_opportunity.organization == opportunity.organization
        assert new_opportunity.supervising_organization == opportunity.program.organization

    def test_delivering_organization_may_also_supervise(self, opportunity):
        form = self._create_form(opportunity, supervising_organization=opportunity.organization.pk)

        assert form.is_valid(), form.errors
        new_opportunity = form.save()

        assert new_opportunity.organization == opportunity.organization
        assert new_opportunity.supervising_organization == opportunity.organization


@pytest.mark.django_db
@pytest.mark.usefixtures("switch_enable_program_access_redesign_enabled")
class TestSupervisingOrganizationOnEdit(SupervisingOrganizationFormTestBase):
    def test_initial_is_current_supervisor(self, opportunity):
        opportunity.supervising_organization = opportunity.organization
        opportunity.save()

        form = OpportunityInitUpdateForm(
            instance=opportunity,
            user=opportunity.api_key.user,
            org_slug=opportunity.organization.slug,
            program=opportunity.program,
        )

        assert form.fields["supervising_organization"].initial == opportunity.organization

    def test_changing_supervisor_moves_oversight(self, opportunity):
        """Both organizations are accepted applicants and nothing else.

        The delivering organization, the program's own organization and the funder all hold
        ADMIN regardless of who supervises, so only an applicant's access isolates the
        effect of the supervisor role itself.
        """
        previous, incoming = OrganizationFactory(), OrganizationFactory()
        for applicant in (previous, incoming):
            ProgramApplicationFactory(
                organization=applicant, program=opportunity.program, status=ProgramApplicationStatus.ACCEPTED
            )
        opportunity.supervising_organization = previous
        opportunity.save()

        form = self._update_form(opportunity, supervising_organization=incoming.pk)

        assert form.is_valid(), form.errors
        updated = form.save()
        updated.refresh_from_db()

        assert updated.supervising_organization == incoming
        assert org_opportunity_access(incoming, updated) is AccessLevel.ADMIN
        assert org_opportunity_access(previous, updated) is AccessLevel.NONE

    def test_remains_editable_after_workers_have_joined(self, opportunity):
        OpportunityAccessFactory(opportunity=opportunity)

        form = self._update_form(
            opportunity,
            include_locked_fields=False,
            supervising_organization=opportunity.organization.pk,
        )

        assert form.is_valid(), form.errors
        updated = form.save()
        updated.refresh_from_db()

        assert updated.supervising_organization == opportunity.organization

    def test_stale_supervisor_must_be_reassigned(self, opportunity):
        """An org that loses its accepted application stops being a valid supervisor.

        The delivering organization keeps its own application, so only the supervising
        organization field is affected.
        """
        stale_supervisor = OrganizationFactory()
        application = ProgramApplicationFactory(
            organization=stale_supervisor,
            program=opportunity.program,
            status=ProgramApplicationStatus.ACCEPTED,
        )
        opportunity.supervising_organization = stale_supervisor
        opportunity.save()
        application.status = ProgramApplicationStatus.REJECTED
        application.save()

        stale_form = self._update_form(opportunity, supervising_organization=stale_supervisor.pk)

        assert not stale_form.is_valid()
        assert "supervising_organization" in stale_form.errors

        fixed_form = self._update_form(opportunity, supervising_organization=opportunity.program.organization_id)

        assert fixed_form.is_valid(), fixed_form.errors


@pytest.mark.django_db
class TestSupervisingOrganizationDisabled(SupervisingOrganizationFormTestBase):
    @pytest.fixture(autouse=True)
    def clear_switch_cache(self):
        cache.clear()

    def test_field_is_absent_on_create(self, opportunity):
        form = OpportunityInitForm(
            user=opportunity.api_key.user,
            org_slug=opportunity.organization.slug,
            program=opportunity.program,
        )

        assert "supervising_organization" not in form.fields

    def test_field_is_absent_on_edit(self, opportunity):
        form = OpportunityInitUpdateForm(
            instance=opportunity,
            user=opportunity.api_key.user,
            org_slug=opportunity.organization.slug,
            program=opportunity.program,
        )

        assert "supervising_organization" not in form.fields

    def test_posted_value_is_ignored_on_create(self, opportunity):
        form = self._create_form(opportunity, supervising_organization=OrganizationFactory().pk)

        assert form.is_valid(), form.errors

        assert form.save().supervising_organization == opportunity.program.organization

    def test_existing_supervisor_is_unchanged_on_edit(self, opportunity):
        opportunity.supervising_organization = opportunity.organization
        opportunity.save()

        form = self._update_form(opportunity, supervising_organization=OrganizationFactory().pk)

        assert form.is_valid(), form.errors
        updated = form.save()
        updated.refresh_from_db()

        assert updated.supervising_organization == opportunity.organization


@pytest.mark.django_db
class TestSupervisingOrganizationAudit:
    """Installed as database triggers, so changes are recorded regardless of the switch."""

    def test_assignment_and_change_are_recorded(self, opportunity):
        new_supervisor = OrganizationFactory()
        original = opportunity.supervising_organization
        opportunity.supervising_organization = new_supervisor
        opportunity.save()

        events = OpportunitySupervisingOrganizationEvent.objects.filter(pgh_obj=opportunity).order_by("pgh_id")

        assert [event.supervising_organization_id for event in events] == [original.id, new_supervisor.id]

    def test_unrelated_edit_records_nothing(self, opportunity):
        starting_count = OpportunitySupervisingOrganizationEvent.objects.filter(pgh_obj=opportunity).count()

        opportunity.name = "Renamed opportunity"
        opportunity.save()

        assert OpportunitySupervisingOrganizationEvent.objects.filter(pgh_obj=opportunity).count() == starting_count

    def test_existing_active_history_is_unaffected(self, opportunity):
        """The separate tracker must not disturb OpportunityActiveEvent."""
        opportunity.active = not opportunity.active
        opportunity.save()

        assert OpportunityActiveEvent.objects.filter(pgh_obj=opportunity).exists()


@pytest.mark.django_db
@pytest.mark.usefixtures("switch_enable_program_access_redesign_enabled")
class TestSupervisingOrganizationOnChangeForm:
    """OpportunityChangeForm is the Edit page a program manager actually reaches.

    It is guarded only by org membership, so the field must be withheld from the
    delivering organization to keep it from reassigning oversight of its own opportunity.
    """

    @pytest.fixture
    def pm_opportunity(self, opportunity):
        ProgramApplicationFactory(
            organization=opportunity.organization,
            program=opportunity.program,
            status=ProgramApplicationStatus.ACCEPTED,
        )
        return opportunity

    def test_program_manager_can_reassign(self, pm_opportunity):
        request = request_for(pm_opportunity.program.organization, pm_opportunity)

        form = change_form(
            pm_opportunity,
            request,
            supervising_organization=pm_opportunity.organization.pk,
        )

        assert form.is_valid(), form.errors
        updated = form.save()
        updated.refresh_from_db()

        assert updated.supervising_organization == pm_opportunity.organization

    def test_delivering_organization_cannot_see_or_set_it(self, pm_opportunity):
        original = pm_opportunity.supervising_organization
        request = request_for(pm_opportunity.organization, pm_opportunity)

        form = change_form(
            pm_opportunity,
            request,
            supervising_organization=pm_opportunity.organization.pk,
        )

        assert "supervising_organization" not in form.fields
        assert form.is_valid(), form.errors
        updated = form.save()
        updated.refresh_from_db()

        assert updated.supervising_organization == original

    def test_absent_without_a_request(self, pm_opportunity):
        form = OpportunityChangeForm(instance=pm_opportunity)

        assert "supervising_organization" not in form.fields
