import datetime
from unittest.mock import patch

import pytest
from waffle.testutils import override_switch

from commcare_connect.commcarehq.tests.factories import HQServerFactory
from commcare_connect.flags.switch_names import OPTIONAL_DAILY_LIMIT
from commcare_connect.opportunity.models import PaymentUnit
from commcare_connect.opportunity.tests.factories import (
    CommCareAppFactory,
    DeliverUnitFactory,
    DeliveryTypeFactory,
    HQApiKeyFactory,
    OpportunityClaimFactory,
    OpportunityFactory,
    PaymentUnitFactory,
)
from commcare_connect.program.tests.factories import ProgramFactory


@pytest.fixture
def opp_with_deliver_units(program_manager_org, organization):
    """An opportunity with two deliver units, ready for payment unit tests."""
    program = ProgramFactory(organization=program_manager_org)
    hq_server = HQServerFactory()
    learn_app = CommCareAppFactory(organization=organization, hq_server=hq_server)
    deliver_app = CommCareAppFactory(organization=organization, hq_server=hq_server)
    opportunity = OpportunityFactory(
        program=program,
        organization=organization,
        learn_app=learn_app,
        deliver_app=deliver_app,
        active=False,
        hq_server=hq_server,
    )
    du1 = DeliverUnitFactory(app=deliver_app, slug="du-1", name="DU 1", payment_unit=None)
    du2 = DeliverUnitFactory(app=deliver_app, slug="du-2", name="DU 2", payment_unit=None)
    return opportunity, du1, du2


@pytest.mark.django_db
class TestPaymentUnits:
    def test_create_payment_units(self, api_client, program_manager_org_user_admin, opp_with_deliver_units):
        opportunity, du1, du2 = opp_with_deliver_units
        api_client.force_authenticate(program_manager_org_user_admin)
        response = _post_payment_units(
            api_client=api_client,
            opportunity=opportunity,
            payment_units=[_payment_unit(required=[du1.id], optional=[du2.id])],
        )
        assert response.status_code == 201
        assert len(response.data["payment_units"]) == 1
        assert (response.data["payment_units"][0]["amount"], response.data["payment_units"][0]["org_amount"]) == (
            500,
            100,
        )
        pu = PaymentUnit.objects.get(opportunity=opportunity)
        assert pu.name == "Visit"
        assert pu.amount == 500
        assert pu.org_amount == 100
        rate = pu.pay_rates.get()
        assert (rate.flw_amount, rate.org_amount, rate.created_by) == (500, 100, program_manager_org_user_admin.email)
        deliver_units = pu.deliver_units.all()
        required = [d for d in deliver_units if not d.optional]
        optional = [d for d in deliver_units if d.optional]
        assert len(required) == 1
        assert len(optional) == 1

    def test_payment_unit_invalid_deliver_unit(
        self, api_client, program_manager_org_user_admin, opp_with_deliver_units
    ):
        opportunity, du1, du2 = opp_with_deliver_units
        api_client.force_authenticate(program_manager_org_user_admin)
        response = _post_payment_units(
            api_client=api_client, opportunity=opportunity, payment_units=[_payment_unit(required=[99999])]
        )
        assert response.status_code == 400

    def test_payment_unit_missing_org_amount(self, api_client, program_manager_org_user_admin, opp_with_deliver_units):
        opportunity, du1, du2 = opp_with_deliver_units
        payment_unit = _payment_unit(required=[du1.id])
        del payment_unit["org_amount"]
        api_client.force_authenticate(program_manager_org_user_admin)
        response = _post_payment_units(api_client=api_client, opportunity=opportunity, payment_units=[payment_unit])
        assert response.status_code == 400

    @pytest.mark.parametrize(
        "switch_active, max_daily_payload, expected_status, expected_max_daily",
        [
            pytest.param(True, {"max_daily": None}, 201, [None], id="null_with_switch_on"),
            pytest.param(False, {"max_daily": None}, 400, [], id="null_with_switch_off"),
            pytest.param(True, {}, 400, [], id="missing_with_switch_on"),
        ],
    )
    def test_payment_unit_without_daily_limit(
        self,
        api_client,
        program_manager_org_user_admin,
        opp_with_deliver_units,
        switch_active,
        max_daily_payload,
        expected_status,
        expected_max_daily,
    ):
        opportunity, du1, _ = opp_with_deliver_units
        api_client.force_authenticate(program_manager_org_user_admin)
        with override_switch(OPTIONAL_DAILY_LIMIT, active=switch_active):
            response = api_client.post(
                f"/api/opportunities/{opportunity.opportunity_id}/payment_units/",
                {
                    "payment_units": [
                        {
                            "name": "Bonus",
                            "amount": 500,
                            "org_amount": 100,
                            "max_total": 1,
                            "required_deliver_units": [du1.id],
                            **max_daily_payload,
                        }
                    ]
                },
                format="json",
            )

        assert response.status_code == expected_status
        assert list(PaymentUnit.objects.filter(opportunity=opportunity).values_list("max_daily", flat=True)) == (
            expected_max_daily
        )

    def test_payment_unit_rejects_overlap_between_required_and_optional(
        self, api_client, program_manager_org_user_admin, opp_with_deliver_units
    ):
        opportunity, du1, du2 = opp_with_deliver_units
        api_client.force_authenticate(program_manager_org_user_admin)
        response = _post_payment_units(
            api_client=api_client,
            opportunity=opportunity,
            payment_units=[_payment_unit(required=[du1.id], optional=[du1.id])],
        )
        assert response.status_code == 400

    @pytest.mark.parametrize("required", [None, []], ids=["missing", "empty"])
    def test_payment_unit_needs_a_required_deliver_unit(
        self, api_client, program_manager_org_user_admin, opp_with_deliver_units, required
    ):
        opportunity, _, du2 = opp_with_deliver_units
        payment_unit = _payment_unit(required=required or [], optional=[du2.id])
        if required is None:
            del payment_unit["required_deliver_units"]
        api_client.force_authenticate(program_manager_org_user_admin)
        response = _post_payment_units(api_client=api_client, opportunity=opportunity, payment_units=[payment_unit])
        assert response.status_code == 400
        assert "required_deliver_units" in response.data["payment_units"][0]
        assert not PaymentUnit.objects.filter(opportunity=opportunity).exists()

    def test_payment_unit_rejects_start_before_opportunity(
        self, api_client, program_manager_org_user_admin, opp_with_deliver_units
    ):
        opportunity, du1, du2 = opp_with_deliver_units
        api_client.force_authenticate(program_manager_org_user_admin)
        payment_unit = {
            **_payment_unit(required=[du1.id]),
            "start_date": (opportunity.start_date - datetime.timedelta(days=1)).isoformat(),
        }
        response = _post_payment_units(api_client=api_client, opportunity=opportunity, payment_units=[payment_unit])
        assert response.status_code == 400
        assert "opportunity's start date" in str(response.data)

    def test_payment_unit_rejects_already_assigned_deliver_unit(
        self, api_client, program_manager_org_user_admin, opp_with_deliver_units
    ):
        opportunity, du1, du2 = opp_with_deliver_units
        du1.payment_unit = PaymentUnitFactory(opportunity=opportunity, amount=1, org_amount=1, max_total=1)
        du1.save()

        api_client.force_authenticate(program_manager_org_user_admin)
        response = _post_payment_units(
            api_client=api_client, opportunity=opportunity, payment_units=[_payment_unit(required=[du1.id])]
        )
        assert response.status_code == 400

    def test_payment_unit_rejects_same_du_across_multiple_payment_units_in_request(
        self, api_client, program_manager_org_user_admin, opp_with_deliver_units
    ):
        opportunity, du1, du2 = opp_with_deliver_units
        api_client.force_authenticate(program_manager_org_user_admin)
        response = _post_payment_units(
            api_client=api_client,
            opportunity=opportunity,
            payment_units=[
                _payment_unit(name="Visit A", required=[du1.id]),
                _payment_unit(name="Visit B", required=[du1.id]),  # conflict
            ],
        )
        assert response.status_code == 400

    def test_payment_units_rejected_when_budget_cannot_cover_claimants(
        self, api_client, program_manager_org_user_admin, opp_with_deliver_units
    ):
        """Adding payment units the budget can't fund for existing claimants is rejected."""
        opportunity, du1, du2 = opp_with_deliver_units
        opportunity.total_budget = 1500
        opportunity.save()
        # 3 workers have already claimed; a single 100 * (5 + 0) unit needs 500 * 3 = 1500 (ok),
        # but the request below adds a second unit, doubling the per-user cost beyond the budget.
        OpportunityClaimFactory.create_batch(
            3, opportunity_access__opportunity=opportunity, opportunity_access__accepted=True
        )
        api_client.force_authenticate(program_manager_org_user_admin)
        response = api_client.post(
            f"/api/opportunities/{opportunity.opportunity_id}/payment_units/",
            {
                "payment_units": [
                    {
                        "name": "Visit A",
                        "amount": 5,
                        "org_amount": 0,
                        "max_total": 100,
                        "max_daily": 10,
                        "required_deliver_units": [du1.id],
                    },
                    {
                        "name": "Visit B",
                        "amount": 5,
                        "org_amount": 0,
                        "max_total": 100,
                        "max_daily": 10,
                        "required_deliver_units": [du2.id],
                    },
                ]
            },
            format="json",
        )
        assert response.status_code == 400
        assert "budget cannot give the full limit" in str(response.data)
        assert not PaymentUnit.objects.filter(opportunity=opportunity).exists()

    def test_payment_units_cross_tenant_rejected(self, api_client, opp_with_deliver_units):
        """Admin of a different program manager org cannot add payment units to someone else's opportunity."""
        opportunity, du1, du2 = opp_with_deliver_units
        # Create a separate program manager org — the user there has no relation to opportunity
        from commcare_connect.users.tests.factories import ProgramManagerOrgWithUsersFactory

        other_pm_org = ProgramManagerOrgWithUsersFactory()
        other_admin = other_pm_org.memberships.filter(role="admin").first().user
        api_client.force_authenticate(other_admin)
        response = _post_payment_units(
            api_client=api_client, opportunity=opportunity, payment_units=[_payment_unit(required=[du1.id])]
        )
        assert response.status_code == 403


def _post_payment_units(*, api_client, opportunity, payment_units):
    return api_client.post(
        f"/api/opportunities/{opportunity.opportunity_id}/payment_units/",
        {"payment_units": payment_units},
        format="json",
    )


def _payment_unit(*, required, optional=(), name="Visit"):
    return {
        "name": name,
        "description": "A visit",
        "amount": 500,
        "org_amount": 100,
        "max_total": 50,
        "max_daily": 10,
        "required_deliver_units": list(required),
        "optional_deliver_units": list(optional),
    }


@pytest.mark.django_db
class TestActivateOpportunity:
    def test_activate_success(self, api_client, program_manager_org_user_admin, opp_with_deliver_units):
        opportunity, du1, du2 = opp_with_deliver_units
        PaymentUnitFactory(opportunity=opportunity, amount=100, org_amount=10, max_total=50)
        api_client.force_authenticate(program_manager_org_user_admin)
        response = api_client.post(
            f"/api/opportunities/{opportunity.opportunity_id}/activate/",
        )
        assert response.status_code == 200
        opportunity.refresh_from_db()
        assert opportunity.active is True

    def test_activate_no_payment_units(
        self, api_client, program_manager_org_user_admin, program_manager_org, organization
    ):
        program = ProgramFactory(organization=program_manager_org)
        opportunity = OpportunityFactory(
            program=program,
            organization=organization,
            active=False,
        )
        # No payment units created
        api_client.force_authenticate(program_manager_org_user_admin)
        response = api_client.post(
            f"/api/opportunities/{opportunity.opportunity_id}/activate/",
        )
        assert response.status_code == 400

    def test_activate_already_active(self, api_client, program_manager_org_user_admin, active_opportunity):
        api_client.force_authenticate(program_manager_org_user_admin)
        response = api_client.post(
            f"/api/opportunities/{active_opportunity.opportunity_id}/activate/",
        )
        assert response.status_code == 400

    @pytest.mark.parametrize(
        "end_date", [datetime.date.today() - datetime.timedelta(days=1), None], ids=["ended", "no_end_date"]
    )
    def test_activate_rejected_without_valid_end_date(
        self, api_client, program_manager_org_user_admin, opp_with_deliver_units, end_date
    ):
        opportunity, du1, du2 = opp_with_deliver_units
        PaymentUnitFactory(opportunity=opportunity, amount=100, org_amount=10, max_total=50)
        opportunity.end_date = end_date
        opportunity.save(update_fields=["end_date"])
        api_client.force_authenticate(program_manager_org_user_admin)
        response = api_client.post(
            f"/api/opportunities/{opportunity.opportunity_id}/activate/",
        )
        assert response.status_code == 400
        opportunity.refresh_from_db()
        assert opportunity.active is False

    @pytest.mark.parametrize(
        "shared_app, other_active, expected_status",
        [
            ("learn_app", True, 400),
            ("deliver_app", True, 400),
            ("learn_app", False, 200),
            (None, True, 200),
        ],
        ids=["shared_learn_app", "shared_deliver_app", "shared_with_inactive", "no_shared_app"],
    )
    def test_activate_with_app_used_by_another_opportunity(
        self,
        api_client,
        program_manager_org_user_admin,
        opp_with_deliver_units,
        organization,
        shared_app,
        other_active,
        expected_status,
    ):
        opportunity, du1, du2 = opp_with_deliver_units
        PaymentUnitFactory(opportunity=opportunity, amount=100, org_amount=10, max_total=50)
        other_apps = {"learn_app": CommCareAppFactory(), "deliver_app": CommCareAppFactory()}
        if shared_app:
            # Same HQ app id on a different CommCareApp row, as when two opportunities import one app.
            other_apps[shared_app] = CommCareAppFactory(cc_app_id=getattr(opportunity, shared_app).cc_app_id)
        OpportunityFactory(organization=organization, active=other_active, **other_apps)

        api_client.force_authenticate(program_manager_org_user_admin)
        response = api_client.post(f"/api/opportunities/{opportunity.opportunity_id}/activate/")

        assert response.status_code == expected_status
        opportunity.refresh_from_db()
        assert opportunity.active is (expected_status == 200)


@pytest.mark.django_db
class TestInviteUsers:
    @patch("commcare_connect.opportunity.api.views.automation.add_connect_users")
    def test_invite_users_success(
        self, mock_add_users, api_client, program_manager_org_user_admin, active_opportunity
    ):
        api_client.force_authenticate(program_manager_org_user_admin)
        response = api_client.post(
            f"/api/opportunities/{active_opportunity.opportunity_id}/invite_users/",
            {"phone_numbers": ["+265999111222", "+265999333444"]},
            format="json",
        )
        assert response.status_code == 202
        assert response.data["invited_count"] == 2
        mock_add_users.delay.assert_called_once_with(["+265999111222", "+265999333444"], active_opportunity.id)

    @pytest.mark.parametrize("changes", [{"active": False}, {"end_date": None}], ids=["inactive", "no_end_date"])
    def test_invite_users_rejected(self, api_client, program_manager_org_user_admin, active_opportunity, changes):
        for field, value in changes.items():
            setattr(active_opportunity, field, value)
        active_opportunity.save(update_fields=list(changes))
        api_client.force_authenticate(program_manager_org_user_admin)
        response = api_client.post(
            f"/api/opportunities/{active_opportunity.opportunity_id}/invite_users/",
            {"phone_numbers": ["+265999111222"]},
            format="json",
        )
        assert response.status_code == 400
        opportunity = active_opportunity
        assert not (opportunity.userinvite_set.exists() or opportunity.opportunityaccess_set.exists())

    def test_invite_users_empty_list(self, api_client, program_manager_org_user_admin, active_opportunity):
        api_client.force_authenticate(program_manager_org_user_admin)
        response = api_client.post(
            f"/api/opportunities/{active_opportunity.opportunity_id}/invite_users/",
            {"phone_numbers": []},
            format="json",
        )
        assert response.status_code == 400


@pytest.mark.django_db
@pytest.mark.usefixtures("hq_grants_app_access")
class TestFullPipeline:
    @patch("commcare_connect.program.api.serializers.get_applications_for_user_by_domain")
    @patch("commcare_connect.opportunity.api.views.automation.add_connect_users")
    @patch("commcare_connect.opportunity.tasks.get_connect_blocks_for_app")
    @patch("commcare_connect.opportunity.tasks.get_deliver_units_for_app")
    def test_full_automation_flow(
        self,
        mock_deliver_units,
        mock_learn_modules,
        mock_add_users,
        mock_hq_apps,
        api_client,
        program_manager_org,
        program_manager_org_user_admin,
        organization,
    ):
        mock_hq_apps.return_value = [
            {"id": "learn-e2e", "name": "E2E Learn App"},
            {"id": "deliver-e2e", "name": "E2E Deliver App"},
        ]
        from commcare_connect.opportunity.app_xml import DeliverUnit as DeliverUnitData
        from commcare_connect.opportunity.app_xml import Module

        mock_learn_modules.return_value = [Module(id="mod-1", name="Module 1", description="Desc", time_estimate=10)]
        mock_deliver_units.return_value = [
            DeliverUnitData(id="du-1", name="Deliver Unit 1"),
        ]

        delivery_type = DeliveryTypeFactory(slug="test-delivery")
        hq_server = HQServerFactory()
        hq_api_key = HQApiKeyFactory(user=program_manager_org_user_admin, hq_server=hq_server)
        api_client.force_authenticate(program_manager_org_user_admin)
        # Dates around today, so the opportunity hasn't ended when the flow activates it.
        start_date = (datetime.date.today() - datetime.timedelta(days=30)).isoformat()
        end_date = (datetime.date.today() + datetime.timedelta(days=180)).isoformat()

        # Step 1: Create program
        response = api_client.post(
            "/api/programs/",
            {
                "name": "E2E Program",
                "description": "End to end test",
                "organization": program_manager_org.slug,
                "delivery_type": delivery_type.slug,
                "budget": 500000,
                "currency": "USD",
                "country": "United States of America",
                "start_date": start_date,
                "end_date": end_date,
            },
            format="json",
        )
        assert response.status_code == 201
        program_id = response.data["program_id"]

        # Step 2: Invite org
        response = api_client.post(
            f"/api/programs/{program_id}/applications/",
            {"organization": organization.slug},
            format="json",
        )
        assert response.status_code == 201
        application_id = response.data["program_application_id"]

        # Step 3: Accept org
        response = api_client.post(f"/api/programs/{program_id}/applications/{application_id}/accept/")
        assert response.status_code == 200

        # Step 4: Create opportunity
        response = api_client.post(
            f"/api/programs/{program_id}/opportunities/",
            {
                "name": "E2E Opportunity",
                "description": "Test opportunity",
                "short_description": "Short",
                "organization": organization.slug,
                "start_date": start_date,
                "end_date": end_date,
                "total_budget": 100000,
                "learn_app": {
                    "hq_server_url": hq_server.url,
                    "api_key": hq_api_key.api_key,
                    "cc_domain": "e2e-domain",
                    "cc_app_id": "learn-e2e",
                    "description": "Learn desc",
                    "passing_score": 75,
                },
                "deliver_app": {
                    "hq_server_url": hq_server.url,
                    "api_key": hq_api_key.api_key,
                    "cc_domain": "e2e-domain",
                    "cc_app_id": "deliver-e2e",
                },
            },
            format="json",
        )
        assert response.status_code == 201
        opportunity_id = response.data["opportunity_id"]
        deliver_unit_id = response.data["deliver_app"]["deliver_units"][0]["id"]

        # Step 5: Add payment units
        response = api_client.post(
            f"/api/opportunities/{opportunity_id}/payment_units/",
            {
                "payment_units": [
                    {
                        "name": "Visit",
                        "description": "A visit",
                        "amount": 500,
                        "org_amount": 100,
                        "max_total": 50,
                        "max_daily": 10,
                        "required_deliver_units": [deliver_unit_id],
                        "optional_deliver_units": [],
                    }
                ]
            },
            format="json",
        )
        assert response.status_code == 201

        # Step 6: Activate
        response = api_client.post(
            f"/api/opportunities/{opportunity_id}/activate/",
        )
        assert response.status_code == 200
        assert response.data["active"] is True

        # Step 7: Invite users
        response = api_client.post(
            f"/api/opportunities/{opportunity_id}/invite_users/",
            {"phone_numbers": ["+265999111222"]},
            format="json",
        )
        assert response.status_code == 202
        mock_add_users.delay.assert_called_once()
