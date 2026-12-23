import inspect
import json
from datetime import UTC, date, datetime, time, timedelta
from http import HTTPStatus
from unittest import mock
from urllib.parse import urlencode
from uuid import uuid4

import pghistory
import pytest
from django.contrib.messages import get_messages
from django.core.files.base import ContentFile
from django.core.files.storage import storages
from django.core.files.storage.handler import StorageHandler
from django.core.files.uploadedfile import SimpleUploadedFile
from django.template import Context
from django.test import Client
from django.urls import get_resolver, reverse
from django.utils.timezone import now
from django_htmx.middleware import HtmxDetails
from django_tables2 import RequestConfig
from pytest_django.asserts import assertContains
from waffle.testutils import override_switch

from commcare_connect.commcarehq.tests.factories import HQServerFactory
from commcare_connect.connect_id_client.models import ConnectIdUser
from commcare_connect.flags.flag_names import MICROPLANNING, WEEKLY_PERFORMANCE_REPORT
from commcare_connect.flags.models import Flag
from commcare_connect.flags.switch_names import WORKER_VISITS_TASKS
from commcare_connect.microplanning.tests.factories import WorkAreaInaccessibilityRequestFactory
from commcare_connect.opportunity.exceptions import TaskAlreadyAssignedError, WorkersNotFound
from commcare_connect.opportunity.forms import AddBudgetExistingUsersForm
from commcare_connect.opportunity.forms.invoices import AutomatedPaymentInvoiceForm
from commcare_connect.opportunity.helpers import OpportunityData, TieredQueryset
from commcare_connect.opportunity.models import (
    AssignedTask,
    AssignedTaskStatus,
    CompletedWorkStatus,
    FormJsonValidationRules,
    HQApiKey,
    InvoiceStatus,
    Opportunity,
    OpportunityAccess,
    OpportunityActiveEvent,
    OpportunityClaim,
    OpportunityClaimLimit,
    Payment,
    PaymentInvoice,
    PaymentUnit,
    TaskType,
    UserInvite,
    UserInviteStatus,
    VisitReviewStatus,
    VisitValidationStatus,
)
from commcare_connect.opportunity.tables import (
    OpportunityTable,
    ProgramManagerOpportunityTable,
)
from commcare_connect.opportunity.tables.assigned_tasks import (
    TaskTable,
)
from commcare_connect.opportunity.tasks import invite_user
from commcare_connect.opportunity.tests.factories import (
    AssignedTaskFactory,
    AudioAttachmentFactory,
    BlobMetaFactory,
    CompletedWorkFactory,
    CompletedWorkInvoiceFactory,
    DeliverUnitFactory,
    DeliveryTypeFactory,
    FormJsonValidationRulesFactory,
    OpportunityAccessFactory,
    OpportunityClaimFactory,
    OpportunityClaimLimitFactory,
    OpportunityFactory,
    OpportunityVerificationFlagsFactory,
    OrganizationFactory,
    PaymentFactory,
    PaymentInvoiceFactory,
    PaymentUnitFactory,
    TaskTypeFactory,
    UserInviteFactory,
    UserVisitFactory,
)
from commcare_connect.opportunity.utils.invoice_export import invoice_pdf_filename
from commcare_connect.opportunity.views import (
    OpportunityList,
    _fixed_hq_server,
    add_api_key,
    api_key_owner_warning,
    get_export_task_id,
    link_deliver_units,
    pinned_api_key_form,
)
from commcare_connect.opportunity.views.worker import WorkerPaymentsView
from commcare_connect.organization.models import Organization, UserOrganizationMembership
from commcare_connect.program.tests.factories import ProgramFactory
from commcare_connect.program.utils import AccessLevel
from commcare_connect.users.models import User
from commcare_connect.users.tests.factories import (
    MembershipFactory,
    OrgWithUsersFactory,
    ProgramManagerOrgWithUsersFactory,
    UserFactory,
)
from commcare_connect.users.tests.test_connections import _create_social_app
from commcare_connect.utils.commcarehq_api import CommCareHQAPIException
from commcare_connect.utils.ocs_api import OcsApiError
from commcare_connect.utils.test_utils import make_membership


@pytest.mark.django_db
def test_add_budget_existing_users(
    organization: Organization, org_user_member: User, opportunity: Opportunity, mobile_user: User, client: Client
):
    # access = OpportunityAccessFactory(user=user, opportunity=opportunity, accepted=True)
    # claim = OpportunityClaimFactory(end_date=opportunity.end_date, opportunity_access=access)
    payment_units = PaymentUnitFactory.create_batch(2, opportunity=opportunity, amount=1, max_total=100, org_amount=0)
    budget_per_user = sum([p.max_total * p.amount for p in payment_units])
    opportunity.total_budget = budget_per_user

    opportunity.organization = organization
    opportunity.save()
    access = OpportunityAccess.objects.get(opportunity=opportunity, user=mobile_user)
    claim = OpportunityClaimFactory(opportunity_access=access, end_date=opportunity.end_date)
    ocl = OpportunityClaimLimitFactory(opportunity_claim=claim, payment_unit=payment_units[0], max_visits=10)
    assert opportunity.total_budget == 200
    assert opportunity.claimed_budget == 10
    end_date = now().date()

    url = reverse("opportunity:add_budget_existing_users", args=(organization.slug, opportunity.pk))
    client.force_login(org_user_member)
    response = client.post(
        url,
        data=dict(
            selected_users=[claim.id],
            number_of_visits=5,
            end_date=end_date,
            adjustment_type=AddBudgetExistingUsersForm.AdjustmentType.INCREASE_VISITS,
        ),
    )
    assert response.status_code == 302
    opportunity = Opportunity.objects.get(pk=opportunity.pk)
    assert opportunity.total_budget == 200
    assert opportunity.claimed_budget == 15
    limit = OpportunityClaimLimit.objects.get(pk=ocl.pk)
    assert limit.max_visits == 15
    assert limit.opportunity_claim.end_date == end_date
    assert limit.end_date == end_date


def test_add_budget_existing_users_for_opportunity(
    client, program_manager_org, org_user_admin, organization, mobile_user
):
    payment_per_visit = 5
    org_pay_per_visit = 1
    max_visits_per_user = 10

    budget_per_user = max_visits_per_user * (payment_per_visit + org_pay_per_visit)
    initial_total_budget = budget_per_user * 2

    opportunity, claim, claim_limit = _create_opportunity_with_claim(
        program_manager_org=program_manager_org,
        organization=organization,
        mobile_user=mobile_user,
        total_budget=initial_total_budget,
        payment_per_visit=payment_per_visit,
        org_pay_per_visit=org_pay_per_visit,
        max_visits_per_user=max_visits_per_user,
    )

    assert opportunity.total_budget == initial_total_budget
    assert opportunity.claimed_budget == budget_per_user

    url = reverse("opportunity:add_budget_existing_users", args=(opportunity.organization.slug, opportunity.pk))
    client.force_login(org_user_admin)

    number_of_visits = 10
    # Budget calculation breakdown: opp_budget=120 Initial_claimed: 60 increase: 60 Final: 120 - Still under opp_budget

    budget_increase = (payment_per_visit + org_pay_per_visit) * number_of_visits
    expected_claimed_budget = budget_per_user + budget_increase

    response = client.post(
        url,
        data={
            "selected_users": [claim.id],
            "number_of_visits": number_of_visits,
            "adjustment_type": AddBudgetExistingUsersForm.AdjustmentType.INCREASE_VISITS,
        },
    )
    assert response.status_code == HTTPStatus.FOUND

    opportunity.refresh_from_db()
    claim_limit.refresh_from_db()

    assert opportunity.total_budget == initial_total_budget
    assert opportunity.claimed_budget == expected_claimed_budget
    assert claim_limit.max_visits == max_visits_per_user + number_of_visits

    number_of_visits = 1
    # Budget calculation breakdown: Previous: claimed 120 increase: 6 final: 126 - Exceeds opp_budget budget of 120

    response = client.post(
        url,
        data={
            "selected_users": [claim.id],
            "number_of_visits": number_of_visits,
            "adjustment_type": AddBudgetExistingUsersForm.AdjustmentType.INCREASE_VISITS,
        },
    )
    assert response.status_code == HTTPStatus.OK
    form = response.context["form"]
    assert "number_of_visits" in form.errors
    assert form.errors["number_of_visits"][0] == "The number of visits being increased exceeds the opportunity budget."


@pytest.mark.django_db
@pytest.mark.parametrize(
    "org_role,expected",
    [
        ("program_owner", True),
        ("supervising", True),
        ("funder", True),
        ("delivery", False),
    ],
)
def test_add_budget_new_users_by_org_role(client, program_manager_org, organization, org_role, expected):
    """Only orgs managing the opportunity (program owner, supervising, funder)
    may add budget for new users; the delivery org cannot."""
    program = ProgramFactory(organization=program_manager_org, budget=1000)
    opportunity = OpportunityFactory(program=program, organization=organization, total_budget=100)
    acting_org = program_manager_org

    if org_role == "delivery":
        acting_org = organization
    elif org_role == "supervising":
        acting_org = OrgWithUsersFactory()
        opportunity.supervising_organization = acting_org
        opportunity.save()
    elif org_role == "funder":
        acting_org = OrgWithUsersFactory()
        program.funder = acting_org
        program.save()

    admin = acting_org.memberships.filter(role="admin").first().user
    client.force_login(admin)

    url = reverse("opportunity:add_budget_new_users", args=(acting_org.slug, opportunity.pk))
    response = client.post(url, data={"total_budget": 150})

    assert response.status_code == HTTPStatus.OK
    opportunity.refresh_from_db()
    if expected:
        assert response.headers.get("HX-Redirect")
        assert opportunity.total_budget == 150
    else:
        assert "Only program managers are allowed" in response.content.decode()
        assert opportunity.total_budget == 100


@pytest.mark.django_db
def test_add_budget_existing_users_per_visit_cost_includes_org_amount(
    organization: Organization, org_user_member: User, opportunity: Opportunity, mobile_user: User, client: Client
):
    payment_unit_1 = PaymentUnitFactory(opportunity=opportunity, amount=3000, org_amount=30984, max_total=12)
    payment_unit_2 = PaymentUnitFactory(opportunity=opportunity, amount=0, org_amount=0, max_total=12)
    opportunity.organization = organization
    opportunity.total_budget = 1_000_000
    opportunity.save()

    access = OpportunityAccess.objects.get(opportunity=opportunity, user=mobile_user)
    claim = OpportunityClaimFactory(opportunity_access=access, end_date=opportunity.end_date)
    OpportunityClaimLimitFactory(opportunity_claim=claim, payment_unit=payment_unit_1, max_visits=12)
    OpportunityClaimLimitFactory(opportunity_claim=claim, payment_unit=payment_unit_2, max_visits=12)

    url = reverse("opportunity:add_budget_existing_users", args=(organization.slug, opportunity.pk))
    client.force_login(org_user_member)
    response = client.get(url)

    per_visit_costs = json.loads(response.context["per_visit_costs_json"])
    assert per_visit_costs[str(claim.id)] == 33984


@pytest.mark.django_db
def test_add_budget_costs_read_the_pay_rate_history(opportunity: Opportunity):
    opportunity.total_budget = 1000
    opportunity.save(update_fields=["total_budget"])
    unit = PaymentUnitFactory(opportunity=opportunity, amount=3, org_amount=1)
    unit.pay_rates.update(flw_amount=7, org_amount=2)
    claim = OpportunityClaimFactory(opportunity_access__opportunity=opportunity)
    OpportunityClaimLimitFactory(opportunity_claim=claim, payment_unit=unit, max_visits=5)
    OpportunityClaimFactory(opportunity_access__opportunity=opportunity)  # no claim limits, so not listed
    claims = OpportunityClaim.objects.filter(opportunity_access__opportunity=opportunity)

    assert opportunity.per_visit_cost_by_claim(claims) == {claim.id: 9}

    form = AddBudgetExistingUsersForm(
        opportunity_claims=claims,
        opportunity=opportunity,
        data={
            "selected_users": [claim.id],
            "number_of_visits": 2,
            "adjustment_type": AddBudgetExistingUsersForm.AdjustmentType.INCREASE_VISITS,
        },
    )
    assert form.is_valid(), form.errors
    assert form.budget_change == 18


@pytest.mark.django_db
def test_decrease_budget_existing_users(
    organization: Organization, org_user_member: User, opportunity: Opportunity, mobile_user: User, client: Client
):
    payment_units = PaymentUnitFactory.create_batch(2, opportunity=opportunity, amount=1, max_total=100, org_amount=0)
    budget_per_user = sum([p.max_total * p.amount for p in payment_units])
    opportunity.total_budget = budget_per_user

    opportunity.organization = organization
    opportunity.save()
    access = OpportunityAccess.objects.get(opportunity=opportunity, user=mobile_user)
    claim = OpportunityClaimFactory(opportunity_access=access, end_date=opportunity.end_date)
    ocl = OpportunityClaimLimitFactory(opportunity_claim=claim, payment_unit=payment_units[0], max_visits=10)
    assert opportunity.total_budget == 200
    assert opportunity.claimed_budget == 10
    end_date = now().date()

    url = reverse("opportunity:add_budget_existing_users", args=(organization.slug, opportunity.pk))
    client.force_login(org_user_member)
    response = client.post(
        url,
        data=dict(
            selected_users=[claim.id],
            number_of_visits=5,
            adjustment_type=AddBudgetExistingUsersForm.AdjustmentType.DECREASE_VISITS,
            end_date=end_date,
        ),
    )
    assert response.status_code == 302
    opportunity = Opportunity.objects.get(pk=opportunity.pk)
    assert opportunity.total_budget == 200
    assert opportunity.claimed_budget == 5
    limit = OpportunityClaimLimit.objects.get(pk=ocl.pk)
    assert limit.max_visits == 5
    assert limit.opportunity_claim.end_date == end_date
    assert limit.end_date == end_date


@pytest.mark.django_db
def test_decrease_budget_existing_users_for_opportunity(
    client, program_manager_org, org_user_admin, organization, mobile_user
):
    payment_per_visit = 5
    org_pay_per_visit = 1
    max_visits_per_user = 10

    budget_per_user = max_visits_per_user * (payment_per_visit + org_pay_per_visit)
    initial_total_budget = budget_per_user * 2

    opportunity, claim, claim_limit = _create_opportunity_with_claim(
        program_manager_org=program_manager_org,
        organization=organization,
        mobile_user=mobile_user,
        total_budget=initial_total_budget,
        payment_per_visit=payment_per_visit,
        org_pay_per_visit=org_pay_per_visit,
        max_visits_per_user=max_visits_per_user,
    )

    assert opportunity.total_budget == initial_total_budget
    assert opportunity.claimed_budget == budget_per_user

    url = reverse("opportunity:add_budget_existing_users", args=(opportunity.organization.slug, opportunity.pk))
    client.force_login(org_user_admin)

    decrease_visits = 5
    # Budget calculation: decrease by 5 visits = 5 * (5 + 1) = 30

    budget_decrease = (payment_per_visit + org_pay_per_visit) * decrease_visits
    expected_claimed_budget = budget_per_user - budget_decrease

    response = client.post(
        url,
        data={
            "selected_users": [claim.id],
            "number_of_visits": decrease_visits,
            "adjustment_type": AddBudgetExistingUsersForm.AdjustmentType.DECREASE_VISITS,
        },
    )
    assert response.status_code == HTTPStatus.FOUND

    opportunity.refresh_from_db()
    claim_limit.refresh_from_db()

    # Total budget should remain the same
    assert opportunity.total_budget == initial_total_budget
    assert opportunity.claimed_budget == expected_claimed_budget
    assert claim_limit.max_visits == max_visits_per_user - decrease_visits


def _create_opportunity_with_claim(
    *,
    program_manager_org,
    organization,
    mobile_user,
    total_budget,
    payment_per_visit,
    org_pay_per_visit,
    max_visits_per_user,
):
    """Create an opportunity with one payment unit and a claim for ``mobile_user``."""
    program = ProgramFactory(organization=program_manager_org, budget=200)
    opportunity = OpportunityFactory(program=program, organization=organization, total_budget=total_budget)
    payment_unit = PaymentUnitFactory(
        opportunity=opportunity, max_total=max_visits_per_user, amount=payment_per_visit, org_amount=org_pay_per_visit
    )
    access = OpportunityAccessFactory(opportunity=opportunity, user=mobile_user)
    claim = OpportunityClaimFactory(opportunity_access=access, end_date=opportunity.end_date)
    claim_limit = OpportunityClaimLimitFactory(
        opportunity_claim=claim, payment_unit=payment_unit, max_visits=max_visits_per_user
    )
    return opportunity, claim, claim_limit


@pytest.mark.django_db
def test_decrease_budget_validation_error_completed_visits(
    organization: Organization, org_user_member: User, opportunity: Opportunity, mobile_user: User, client: Client
):
    """Test validation error when trying to decrease visits below completed visits count."""
    payment_units = PaymentUnitFactory.create_batch(2, opportunity=opportunity, amount=1, max_total=100)
    budget_per_user = sum([p.max_total * p.amount for p in payment_units])
    opportunity.total_budget = budget_per_user

    opportunity.organization = organization
    opportunity.save()
    access = OpportunityAccess.objects.get(opportunity=opportunity, user=mobile_user)
    claim = OpportunityClaimFactory(opportunity_access=access, end_date=opportunity.end_date)
    OpportunityClaimLimitFactory(opportunity_claim=claim, payment_unit=payment_units[0], max_visits=10)

    # Create deliver_unit for the payment_unit
    deliver_unit = DeliverUnitFactory(payment_unit=payment_units[0])

    # Create 6 completed visits
    for _ in range(6):
        UserVisitFactory(
            opportunity=opportunity,
            opportunity_access=access,
            deliver_unit=deliver_unit,
            status=VisitValidationStatus.approved,
        )

    url = reverse("opportunity:add_budget_existing_users", args=(organization.slug, opportunity.pk))
    client.force_login(org_user_member)

    # Try to decrease by 8 visits (which would bring max_visits to 2, below the 6 completed)
    response = client.post(
        url,
        data=dict(
            selected_users=[claim.id],
            number_of_visits=8,
            adjustment_type=AddBudgetExistingUsersForm.AdjustmentType.DECREASE_VISITS,
        ),
    )
    assert response.status_code == 200
    form = response.context["form"]
    assert "number_of_visits" in form.errors
    error_message = form.errors["number_of_visits"][0]
    assert "Cannot decrease the number of visits" in error_message
    assert "The visit count cannot be reduced below the number of already completed visits" in error_message


@pytest.mark.django_db
@pytest.mark.parametrize(
    "required_visits, optional_visits, max_decrease",
    [
        pytest.param([4], [8], 6, id="optional_visits_ignored"),
        pytest.param([6, 4], [], 4, id="busiest_required_unit_counts"),
        pytest.param([], [8], 10, id="no_required_visits"),
    ],
)
def test_decrease_budget_counts_visits_like_the_receiver(
    program_manager_org, organization, mobile_user, required_visits, optional_visits, max_decrease
):
    opportunity, claim, claim_limit = _create_opportunity_with_claim(
        program_manager_org=program_manager_org,
        organization=organization,
        mobile_user=mobile_user,
        total_budget=100,
        payment_per_visit=5,
        org_pay_per_visit=1,
        max_visits_per_user=10,
    )
    visits_by_unit = [(False, visits) for visits in required_visits] + [(True, visits) for visits in optional_visits]
    for optional, visits in visits_by_unit:
        deliver_unit = DeliverUnitFactory(payment_unit=claim_limit.payment_unit, optional=optional)
        UserVisitFactory.create_batch(
            visits,
            opportunity=opportunity,
            opportunity_access=claim.opportunity_access,
            deliver_unit=deliver_unit,
            status=VisitValidationStatus.approved,
        )

    def decrease_form(number_of_visits):
        return AddBudgetExistingUsersForm(
            data={
                "selected_users": [claim.id],
                "number_of_visits": number_of_visits,
                "adjustment_type": AddBudgetExistingUsersForm.AdjustmentType.DECREASE_VISITS,
            },
            opportunity_claims=[claim],
            opportunity=opportunity,
        )

    form = decrease_form(max_decrease)
    assert form.is_valid(), form.errors
    assert "number_of_visits" in decrease_form(max_decrease + 1).errors


@pytest.mark.django_db
def test_adjustment_type_required_validation(
    organization: Organization, org_user_member: User, opportunity: Opportunity, mobile_user: User, client: Client
):
    payment_units = PaymentUnitFactory.create_batch(2, opportunity=opportunity, amount=1, max_total=100)
    budget_per_user = sum([p.max_total * p.amount for p in payment_units])
    opportunity.total_budget = budget_per_user

    opportunity.organization = organization
    opportunity.save()
    access = OpportunityAccess.objects.get(opportunity=opportunity, user=mobile_user)
    claim = OpportunityClaimFactory(opportunity_access=access, end_date=opportunity.end_date)
    OpportunityClaimLimitFactory(opportunity_claim=claim, payment_unit=payment_units[0], max_visits=10)

    url = reverse("opportunity:add_budget_existing_users", args=(organization.slug, opportunity.pk))
    client.force_login(org_user_member)

    response = client.post(
        url,
        data=dict(
            selected_users=[claim.id],
            number_of_visits=5,
        ),
    )
    assert response.status_code == 200
    form = response.context["form"]
    assert "adjustment_type" in form.errors
    assert form.errors["adjustment_type"][0] == "Please select an adjustment type for number of visits."


@pytest.mark.django_db
def test_approve_visits(
    client: Client,
    organization,
    opportunity,
):
    justification = "Justification test."

    num_users = 3
    visits = []
    for _ in range(num_users):
        access = OpportunityAccessFactory(opportunity=opportunity)
        v = UserVisitFactory.create(
            opportunity=opportunity,
            opportunity_access=access,
            flagged=True,
            status=VisitValidationStatus.pending,
        )
        visits.append(v)

    user = MembershipFactory.create(organization=opportunity.organization).user
    approve_url = reverse("opportunity:approve_visits", args=(opportunity.organization.slug, opportunity.id))
    client.force_login(user)
    before_update = now()

    response = client.post(
        approve_url,
        {
            "justification": justification,
            "visit_ids[]": [v.id for v in visits],
        },
        follow=True,
    )

    assert response.status_code == HTTPStatus.OK

    # Refresh and validate all visits
    for v in visits:
        v.refresh_from_db()
        assert v.status == VisitValidationStatus.approved
        assert v.status_modified_date >= before_update
        assert v.justification == justification


@pytest.mark.django_db
@pytest.mark.parametrize("role", ["admin", "member", "viewer"])
@pytest.mark.parametrize("actor", ["nm", "pm", "funder", "watcher", "supervisor"])
def test_only_nm_org_can_create_invoices(client: Client, pm_opportunity, actor, role):
    program = pm_opportunity.program
    program.funder = OrganizationFactory(funder=True)
    program.save()
    watcher_org = OrganizationFactory()
    program.watchers.add(watcher_org)
    pm_opportunity.supervising_organization = OrganizationFactory()
    pm_opportunity.save()
    org = {
        "nm": pm_opportunity.organization,
        "pm": program.organization,
        "funder": program.funder,
        "watcher": watcher_org,
        "supervisor": pm_opportunity.supervising_organization,
    }[actor]
    client.force_login(MembershipFactory(organization=org, role=role).user)
    args = (org.slug, pm_opportunity.opportunity_id)

    list_response = client.get(reverse("opportunity:invoice_list", args=args))
    create_response = client.get(reverse("opportunity:invoice_create", args=args))

    # The invoice list needs standard access: watchers and viewers can't open it at all.
    has_standard_access = actor != "watcher" and role != "viewer"
    can_create = actor == "nm" and has_standard_access
    if has_standard_access:
        assert list_response.context["can_create_invoice"] is can_create
    else:
        assert list_response.status_code == HTTPStatus.NOT_FOUND
    assert create_response.status_code == (HTTPStatus.OK if can_create else HTTPStatus.NOT_FOUND)


@pytest.mark.django_db
def test_approve_visits_resets_disagree_and_sets_status_modified_date(client: Client, organization, opportunity):
    access = OpportunityAccessFactory(opportunity=opportunity)
    visit = UserVisitFactory.create(
        opportunity=opportunity,
        opportunity_access=access,
        status=VisitValidationStatus.pending,
        review_status=VisitReviewStatus.disagree,
    )

    user = MembershipFactory.create(organization=opportunity.organization).user
    client.force_login(user)
    approve_url = reverse("opportunity:approve_visits", args=(opportunity.organization.slug, opportunity.id))
    before_update = now()

    response = client.post(approve_url, {"visit_ids[]": [visit.id]}, follow=True)

    assert response.status_code == HTTPStatus.OK
    visit.refresh_from_db()
    assert visit.status == VisitValidationStatus.approved
    assert visit.status_modified_date >= before_update
    assert visit.review_status == VisitReviewStatus.pending
    assert visit.review_status_modified_date >= before_update


@pytest.mark.django_db
def test_reject_visit(client: Client, opportunity):
    reason = "reason test"
    access = OpportunityAccessFactory(opportunity=opportunity)
    visit = UserVisitFactory.create(
        opportunity=opportunity,
        opportunity_access=access,
        status=VisitValidationStatus.pending,
    )
    accept_visit = UserVisitFactory.create(
        opportunity=opportunity,
        opportunity_access=access,
        status=VisitValidationStatus.approved,
        review_status=VisitReviewStatus.agree,
    )

    user = MembershipFactory.create(organization=opportunity.organization).user
    client.force_login(user)
    reject_url = reverse("opportunity:reject_visits", args=(opportunity.organization.slug, opportunity.id))
    before_update = now()
    response = client.post(reject_url, {"reason": reason, "visit_ids[]": [visit.id, accept_visit.id]}, follow=True)
    visit.refresh_from_db()
    assert visit.status == VisitValidationStatus.rejected
    assert visit.reason == reason
    assert visit.status_modified_date >= before_update
    assert response.status_code == HTTPStatus.OK

    accept_visit.refresh_from_db()
    assert accept_visit.status == VisitValidationStatus.approved
    assert accept_visit.reason is None


@pytest.mark.django_db
@pytest.mark.parametrize("post_data", [{}, {"reason": ""}, {"reason": "   "}])
def test_reject_visit_requires_reason(client: Client, opportunity, post_data):
    visit = UserVisitFactory.create(opportunity=opportunity, status=VisitValidationStatus.pending)
    user = MembershipFactory.create(organization=opportunity.organization).user
    client.force_login(user)
    reject_url = reverse("opportunity:reject_visits", args=(opportunity.organization.slug, opportunity.id))

    response = client.post(reject_url, {**post_data, "visit_ids[]": [visit.id]})

    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert response.headers["HX-Trigger"] == "form_error"
    visit.refresh_from_db()
    assert visit.status == VisitValidationStatus.pending
    assert visit.reason is None


@pytest.mark.django_db
def test_approve_previously_rejected_visit_updates_completed_work_status(
    client: Client, organization, program_manager_org, program_manager_org_user_admin, pm_opportunity
):
    # Regression test: approving a previously rejected visit must update CompletedWork.status to approved.
    # Admin approval + PM agree are both required.
    payment_unit = PaymentUnitFactory(opportunity=pm_opportunity)
    deliver_unit = DeliverUnitFactory(payment_unit=payment_unit)
    access = OpportunityAccessFactory(opportunity=pm_opportunity)
    completed_work = CompletedWorkFactory(opportunity_access=access, payment_unit=payment_unit)
    visit = UserVisitFactory.create(
        opportunity=pm_opportunity,
        user=access.user,
        opportunity_access=access,
        deliver_unit=deliver_unit,
        completed_work=completed_work,
        status=VisitValidationStatus.pending,
    )

    admin_user = MembershipFactory.create(organization=organization).user
    client.force_login(admin_user)
    reject_url = reverse("opportunity:reject_visits", args=(organization.slug, pm_opportunity.id))
    approve_url = reverse("opportunity:approve_visits", args=(organization.slug, pm_opportunity.id))

    before_reject = now()
    client.post(reject_url, {"reason": "wrong data", "visit_ids[]": [visit.id]})
    visit.refresh_from_db()
    assert visit.status == VisitValidationStatus.rejected
    assert visit.status_modified_date >= before_reject
    completed_work.refresh_from_db()
    assert completed_work.status == CompletedWorkStatus.rejected

    before_approve = now()
    client.post(approve_url, {"visit_ids[]": [visit.id]})
    visit.refresh_from_db()
    assert visit.status == VisitValidationStatus.approved
    assert visit.status_modified_date >= before_approve

    # PM must agree for CompletedWork to be marked approved
    client.force_login(program_manager_org_user_admin)
    review_url = reverse("opportunity:user_visit_review", args=(program_manager_org.slug, pm_opportunity.id))
    before_review = now()
    client.post(review_url, {"review_status": "agree", "pk": [visit.id]})
    visit.refresh_from_db()
    assert visit.review_status == VisitReviewStatus.agree
    assert visit.review_status_modified_date >= before_review

    completed_work.refresh_from_db()
    assert completed_work.status == CompletedWorkStatus.approved


@pytest.mark.parametrize(
    "review_status, new_status, expected_status, expect_modified_date_set",
    [
        ("pending", "agree", "agree", True),
        ("pending", "disagree", "disagree", True),
        ("agree", "disagree", "agree", False),
        ("disagree", "agree", "agree", True),
        ("disagree", "pending", "disagree", False),
    ],
)
@pytest.mark.django_db
@mock.patch("commcare_connect.opportunity.views.update_payment_accrued")
def test_user_visit_review(
    mock_update_payment_accrued,
    client,
    program_manager_org,
    program_manager_org_user_admin,
    pm_opportunity,
    review_status,
    new_status,
    expected_status,
    expect_modified_date_set,
):
    access = OpportunityAccessFactory(opportunity=pm_opportunity)
    visit = UserVisitFactory.create(opportunity=pm_opportunity, opportunity_access=access, review_status=review_status)
    initial_modified_date = visit.review_status_modified_date
    before_update = now()
    client.force_login(program_manager_org_user_admin)
    url = reverse(
        "opportunity:user_visit_review",
        args=(
            program_manager_org.slug,
            pm_opportunity.id,
        ),
    )
    response = client.post(url, {"review_status": new_status, "pk": [visit.id]})
    assert response.status_code == 200
    visit.refresh_from_db()
    assert visit.review_status == expected_status

    if expect_modified_date_set:
        assert visit.review_status_modified_date >= before_update
    else:
        assert visit.review_status_modified_date == initial_modified_date

    if new_status in ["agree", "disagree"]:
        expected_users = [visit.user] if review_status != "agree" else []
        mock_update_payment_accrued.assert_called_once()
        call_kwargs = mock_update_payment_accrued.call_args.kwargs
        assert call_kwargs["users"] == expected_users
    else:
        mock_update_payment_accrued.assert_not_called()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "filters, expected_count",
    [
        ({}, 4),
        ({"is_test": True}, 1),
        ({"is_test": False}, 3),
        ({"status": [0]}, 2),
        ({"status": [1]}, 1),
        ({"status": [2]}, 1),
        ({"program": ["test-program-1"]}, 1),
        ({"program": ["test-program-2"]}, 1),
        ({"program": ["test-program-1", "test-program-2"]}, 2),
    ],
)
def test_get_opportunity_list_data_all_annotations(organization, filters, expected_count):
    today = now().date()
    three_days_ago = now() - timedelta(days=3)

    program1 = ProgramFactory(organization=organization, name="Test Program 1", slug="test-program-1")
    program2 = ProgramFactory(organization=organization, name="Test Program 2", slug="test-program-2")

    # Active opportunity (status=0)
    opportunity = OpportunityFactory(
        program=program1,
        organization=organization,
        end_date=today + timedelta(days=1),
        active=True,
        is_test=True,
    )

    # Active opportunity (status=0)
    OpportunityFactory(
        program=program2,
        organization=organization,
        name="test opportunity 2",
        end_date=today + timedelta(days=1),
        active=True,
        is_test=False,
    )

    # Ended opportunity (status=1)
    OpportunityFactory(
        organization=organization,
        name="test opportunity 3",
        end_date=today - timedelta(days=1),
        active=True,
        is_test=False,
    )

    # Inactive opportunity (status=2)
    OpportunityFactory(
        organization=organization,
        name="test opportunity 4",
        end_date=today + timedelta(days=1),
        active=False,
        is_test=False,
    )

    # Create OpportunityAccesses
    oa1 = OpportunityAccessFactory(opportunity=opportunity, accepted=True, payment_accrued=1000, last_active=now())
    oa2 = OpportunityAccessFactory(
        opportunity=opportunity, accepted=True, payment_accrued=200, last_active=now() - timedelta(4)
    )
    oa3 = OpportunityAccessFactory(
        opportunity=opportunity, accepted=True, payment_accrued=0, last_active=now() - timedelta(4)
    )

    # Payments
    PaymentFactory(opportunity_access=oa1, amount=100, confirmed=True)
    PaymentFactory(opportunity_access=oa2, amount=50, confirmed=True)
    PaymentFactory(opportunity_access=oa1, amount=999, confirmed=False)
    PaymentFactory(opportunity_access=oa3, amount=0, confirmed=True)

    total_paid = 1149
    total_accrued = 1200

    # Invites
    for _ in range(3):
        UserInviteFactory(opportunity=opportunity, status=UserInviteStatus.invited)
    UserInviteFactory(opportunity=opportunity, status=UserInviteStatus.accepted)

    # Visits
    UserVisitFactory(
        opportunity=opportunity,
        opportunity_access=oa1,
        status=VisitValidationStatus.pending,
        visit_date=now(),
        completed_work__opportunity_access=oa1,
    )

    UserVisitFactory(
        opportunity=opportunity,
        opportunity_access=oa2,
        status=VisitValidationStatus.approved,
        visit_date=three_days_ago - timedelta(days=2),
    )

    UserVisitFactory(
        opportunity=opportunity,
        opportunity_access=oa3,
        status=VisitValidationStatus.rejected,
        visit_date=three_days_ago - timedelta(days=2),
    )

    queryset = OpportunityData(organization, False, filters).get_data()
    assert queryset.count() == expected_count
    if not filters:
        opp = next(item for item in queryset if item.id == opportunity.id)
        assert opp.pending_invites == 3
        assert opp.pending_approvals == 1
        assert opp.total_accrued == total_accrued
        assert opp.total_paid == total_paid
        assert opp.payments_due == total_accrued - total_paid
        assert opp.inactive_workers == 2
        assert opp.status == 0


@pytest.mark.django_db
def test_opportunity_list_excludes_archived(organization):
    today = now().date()
    OpportunityFactory(organization=organization, end_date=today + timedelta(days=1), active=True, archived=False)
    OpportunityFactory(organization=organization, end_date=today + timedelta(days=1), active=True, archived=True)

    queryset = OpportunityData(organization, False, {}).get_data()
    assert queryset.count() == 1


def _listed_names(organization, filters, search_term=None):
    return {opp.name for opp in OpportunityData(organization, False, filters, search_term).get_data()}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "filters, expected",
    [
        ({}, {"jan", "feb", "mar", "open_ended"}),
        ({"start_date": slice(date(2026, 2, 1), None)}, {"feb", "mar", "open_ended"}),
        ({"start_date": slice(None, date(2026, 2, 1))}, {"jan", "feb"}),
        ({"start_date": slice(date(2026, 2, 1), date(2026, 2, 1))}, {"feb"}),
        ({"end_date": slice(date(2026, 2, 28), None)}, {"feb", "mar"}),
        ({"end_date": slice(None, date(2026, 2, 28))}, {"jan", "feb"}),
        ({"end_date": slice(date(2026, 1, 1), date(2026, 12, 31))}, {"jan", "feb", "mar"}),
    ],
)
def test_opportunity_list_filters_by_date_ranges(organization, filters, expected):
    """Bounds are inclusive, and an opportunity without an end date drops out once an end bound is set."""
    for name, start, end in [
        ("jan", date(2026, 1, 1), date(2026, 1, 31)),
        ("feb", date(2026, 2, 1), date(2026, 2, 28)),
        ("mar", date(2026, 3, 1), date(2026, 3, 31)),
        ("open_ended", date(2026, 4, 1), None),
    ]:
        OpportunityFactory(organization=organization, name=name, start_date=start, end_date=end)

    assert _listed_names(organization, filters) == expected


@pytest.mark.django_db
def test_opportunity_list_filters_by_delivery_type(organization):
    chc, nutrition, other = DeliveryTypeFactory.create_batch(3)
    OpportunityFactory(organization=organization, name="chc", delivery_type=chc)
    OpportunityFactory(organization=organization, name="nutrition", delivery_type=nutrition)
    OpportunityFactory(organization=organization, name="other", delivery_type=other)

    assert _listed_names(organization, {"delivery_type": [str(chc.pk), str(nutrition.pk)]}) == {"chc", "nutrition"}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "search_term, expected",
    [
        (None, {"Malaria Kenya", "Malaria Uganda", "Nutrition Kenya"}),
        ("", {"Malaria Kenya", "Malaria Uganda", "Nutrition Kenya"}),
        ("malaria", {"Malaria Kenya", "Malaria Uganda"}),
        ("mal", {"Malaria Kenya", "Malaria Uganda"}),
        ("KENYA", {"Malaria Kenya", "Nutrition Kenya"}),
        ("tb", set()),
    ],
)
def test_opportunity_list_searches_by_name(organization, search_term, expected):
    for name in ("Malaria Kenya", "Malaria Uganda", "Nutrition Kenya"):
        OpportunityFactory(organization=organization, name=name)

    assert _listed_names(organization, {}, search_term) == expected


@pytest.mark.django_db
def test_opportunity_list_search_does_not_match_organization_name(organization):
    OpportunityFactory(organization=organization, name="Malaria")

    assert _listed_names(organization, {}, organization.name) == set()


@pytest.mark.django_db
def test_opportunity_list_search_combines_with_filters(organization):
    today = now().date()
    OpportunityFactory(organization=organization, name="Malaria active", end_date=today + timedelta(days=1))
    OpportunityFactory(organization=organization, name="Malaria ended", end_date=today - timedelta(days=1))
    OpportunityFactory(organization=organization, name="Nutrition active", end_date=today + timedelta(days=1))

    assert _listed_names(organization, {"status": ["0"]}, "malaria") == {"Malaria active"}


@pytest.mark.parametrize(
    "headers, template",
    [
        ({}, "opportunity/opportunities_list.html"),
        ({"HX-Request": "true"}, "opportunity/partials/opportunities_table.html"),
        # Going back to a searched URL whose snapshot htmx no longer has needs the whole page.
        ({"HX-Request": "true", "HX-History-Restore-Request": "true"}, "opportunity/opportunities_list.html"),
    ],
)
def test_opportunity_list_renders_only_the_table_for_htmx_searches(rf, headers, template):
    view = OpportunityList()
    view.request = rf.get("/", headers=headers)
    view.request.htmx = HtmxDetails(view.request)
    view.object_list = Opportunity.objects.none()

    assert view.get_template_names()[0] == template


@pytest.mark.django_db
def test_opportunity_list_response_varies_on_htmx(org_user_admin, organization, client):
    client.force_login(org_user_admin)

    response = client.get(reverse("opportunity:list", args=(organization.slug,)))

    assert "HX-Request" in response["Vary"]
    assert "HX-History-Restore-Request" in response["Vary"]


@pytest.mark.django_db
@pytest.mark.parametrize("can_act_as_program_manager", [True, False])
@pytest.mark.parametrize(
    "order, expected", [("delivery_type_name", ["a", "b", "none"]), ("-delivery_type_name", ["none", "b", "a"])]
)
def test_opportunity_list_sorts_by_delivery_type(organization, can_act_as_program_manager, order, expected):
    OpportunityFactory(organization=organization, name="b", delivery_type=DeliveryTypeFactory(name="Beta"))
    OpportunityFactory(organization=organization, name="none", delivery_type=None)
    OpportunityFactory(organization=organization, name="a", delivery_type=DeliveryTypeFactory(name="Alpha"))

    data = OpportunityData(organization, can_act_as_program_manager, {}).get_data().order_by(order)

    assert [opp.name for opp in data] == expected


def _opportunity_list_view(rf, organization, url):
    view = OpportunityList()
    view.request = rf.get(url)
    view.request.org = organization
    return view


@pytest.mark.django_db
def test_opportunity_list_opens_on_active_non_test(organization, rf):
    today = now().date()
    tomorrow, yesterday = today + timedelta(days=1), today - timedelta(days=1)
    OpportunityFactory(organization=organization, name="active", end_date=tomorrow, is_test=False)
    OpportunityFactory(organization=organization, name="test", end_date=tomorrow, is_test=True)
    OpportunityFactory(organization=organization, name="ended", end_date=yesterday, is_test=False)
    OpportunityFactory(organization=organization, name="inactive", end_date=tomorrow, active=False, is_test=False)

    view = _opportunity_list_view(rf, organization, reverse("opportunity:list", args=(organization.slug,)))

    assert view.filters_applied_count() == 2
    assert _listed_names(organization, view.get_filter_values()) == {"active"}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "query, expected",
    [
        ("filtered=1&start_date_range=last_3_months", ["start_date"]),
        ("filtered=1&start_date_range=custom&start_date_from=2026-01-01&start_date_to=2026-02-01", ["start_date"]),
        ("filtered=1&start_date_range=last_30_days&end_date_range=next_30_days", ["start_date", "end_date"]),
    ],
)
def test_a_date_range_counts_as_one_filter(organization, rf, query, expected):
    view = _opportunity_list_view(rf, organization, f"/?{query}")

    assert sorted(view.get_applied_filters()) == sorted(expected)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "query, status, is_test",
    [
        ("", ["0"], False),
        # A param in the URL wins over its default; the other defaults still apply.
        ("status=1", ["1"], False),
        # Once the user has submitted the filters, the defaults are gone, even when they cleared everything.
        ("filtered=1", None, None),
        ("filtered=1&status=1", ["1"], None),
    ],
)
def test_opportunity_list_defaults_apply_until_filters_are_submitted(organization, rf, query, status, is_test):
    filter_values = _opportunity_list_view(rf, organization, f"/?{query}").get_filter_values()

    assert (filter_values["status"] or None, filter_values["is_test"]) == (status, is_test)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "programs, expected",
    [
        (["malaria"], "malaria"),
        ([], None),
        (["malaria", "nutrition"], None),
        # The filter rejects programs the org can't see.
        (["elsewhere"], None),
    ],
)
def test_opportunity_list_filtered_to_one_program_is_about_that_program(organization, rf, programs, expected):
    # A program's slug comes from its name.
    ProgramFactory(organization=organization, name="malaria")
    ProgramFactory(organization=organization, name="nutrition")
    ProgramFactory(name="elsewhere")
    query = "&".join(f"program={slug}" for slug in programs)
    view = _opportunity_list_view(rf, organization, f"/?filtered=1&{query}")

    program = view.filtered_program()

    assert (program.slug if program else None) == expected


_BACKWARDS_START_DATE = "start_date_range=custom&start_date_from=2026-02-01&start_date_to=2026-01-01"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "query, status, is_test",
    [
        (_BACKWARDS_START_DATE, ["0"], False),
        (f"filtered=1&status=1&{_BACKWARDS_START_DATE}", ["1"], None),
    ],
)
def test_opportunity_list_keeps_the_valid_filters_when_a_date_range_is_invalid(
    organization, rf, query, status, is_test
):
    view = _opportunity_list_view(rf, organization, f"/?{query}")
    filter_values = view.get_filter_values()

    assert "start_date" in view.get_filter_form().errors
    assert (filter_values["status"], filter_values["is_test"], filter_values["start_date"]) == (status, is_test, None)


@pytest.mark.django_db
@pytest.mark.parametrize("query, tracked", [("", False), ("status=1", False), ("filtered=1&status=0", True)])
def test_opportunity_list_tracks_filter_usage_only_once_submitted(organization, rf, query, tracked):
    view = _opportunity_list_view(rf, organization, f"/?{query}")

    assert (view.get_filter_usage_data() is not None) is tracked


@pytest.mark.parametrize(
    "query, expected",
    [
        ("", []),
        ("q=malaria&page=3", []),
        (
            "status=0&status=1&is_test=False&q=malaria&page=2&sort=name",
            [("status", "0"), ("status", "1"), ("is_test", "False"), ("sort", "name")],
        ),
    ],
)
def test_opportunity_list_search_carries_everything_but_query_and_page(rf, query, expected):
    view = OpportunityList()
    view.request = rf.get(f"/?{query}")

    assert view._search_carried_params() == expected


RELATIONSHIPS_ON_THE_LIST = [
    ("delivery", True),
    ("program_org", True),
    ("funder", True),
    ("watcher", True),
    ("supervisor", True),
    ("unrelated", False),
]


@pytest.mark.django_db
@pytest.mark.parametrize("relationship,listed", RELATIONSHIPS_ON_THE_LIST)
def test_opportunity_list_data_covers_every_accessible_relationship(relationship, listed, opp_orgs, pm_opportunity):
    queryset = OpportunityData(opp_orgs[relationship], False, {}).get_data()

    assert [opp.id for opp in queryset] == ([pm_opportunity.id] if listed else [])


@pytest.mark.django_db
@pytest.mark.parametrize(
    "relationship,manages",
    [("delivery", False), ("supervisor", False), ("program_org", True), ("funder", True), ("watcher", True)],
)
def test_opportunity_list_table_follows_the_relationship(relationship, manages, opp_orgs, rf):
    view = OpportunityList()
    view.request = rf.get("/")
    view.request.org = opp_orgs[relationship]

    expected = ProgramManagerOpportunityTable if manages else OpportunityTable
    assert view.get_table_class() is expected


@pytest.mark.django_db
@pytest.mark.parametrize(
    "relationship,offered",
    [("delivery", True), ("supervisor", True), ("funder", True), ("watcher", False)],
)
def test_worker_tab_actions_follow_opportunity_access(relationship, offered, opp_orgs, pm_opportunity, client):
    """Inviting, exporting and importing all need standard access, so a watcher must not be offered them."""
    org = opp_orgs[relationship]
    client.force_login(MembershipFactory(organization=org, role=UserOrganizationMembership.Role.ADMIN).user)
    args = (org.slug, pm_opportunity.opportunity_id)

    # the tab partials, where the actions live, are what an htmx request renders
    tabs = {
        name: client.get(reverse(f"opportunity:{name}", args=args), headers={"hx-request": "true"})
        for name in ("worker_list", "worker_payments", "worker_deliver")
    }

    for response in tabs.values():
        assert response.wsgi_request.opp_access_level.has_standard is offered
    assert (reverse("opportunity:user_invite", args=args) in tabs["worker_list"].content.decode()) is offered


@pytest.mark.django_db
@pytest.mark.parametrize(
    "relationship,offered",
    [("delivery", True), ("supervisor", True), ("funder", True), ("watcher", False)],
)
def test_opportunity_detail_menu_needs_standard_access(relationship, offered, opp_orgs, pm_opportunity, client):
    """Every menu entry needs standard access at least, so a watcher must not be offered the menu."""
    PaymentUnitFactory(opportunity=pm_opportunity, max_total=100, max_daily=5)
    org = opp_orgs[relationship]
    client.force_login(MembershipFactory(organization=org, role=UserOrganizationMembership.Role.ADMIN).user)
    args = (org.slug, pm_opportunity.opportunity_id)

    response = client.get(reverse("opportunity:detail", args=args))
    content = response.content.decode()

    assert response.wsgi_request.opp_access_level.has_standard is offered
    for entry in ("invoice_list", "add_budget_existing_users", "user_invite", "send_message_mobile_users"):
        assert (reverse(f"opportunity:{entry}", args=args) in content) is offered


@pytest.mark.django_db
def test_get_opportunity_list_data_counts_duplicate_approved_deliveries(organization):
    today = now().date()
    opportunity = OpportunityFactory(
        organization=organization, end_date=today + timedelta(days=1), active=True, archived=False
    )
    access = OpportunityAccessFactory(opportunity=opportunity, accepted=True)

    CompletedWorkFactory(opportunity_access=access, status=CompletedWorkStatus.pending, saved_completed_count=1)
    CompletedWorkFactory(opportunity_access=access, status=CompletedWorkStatus.rejected, saved_completed_count=1)
    # A CompletedWork with 2 approved (duplicate) visits should count as 2 deliveries, not 1.
    CompletedWorkFactory(
        opportunity_access=access,
        status=CompletedWorkStatus.approved,
        saved_completed_count=2,
        saved_approved_count=2,
    )

    queryset = OpportunityData(organization, True, {}).get_data()
    opp = next(item for item in queryset if item.id == opportunity.id)

    assert opp.total_deliveries == 4
    assert opp.verified_deliveries == 2


@pytest.mark.django_db
def test_tiered_queryset_basic():
    users = [User.objects.create(username=f"user{i}") for i in range(5)]
    user_ids = [u.id for u in users]
    base_qs = User.objects.filter(id__in=user_ids).order_by("id")

    def data_qs_fn(ids):
        qs = User.objects.filter(id__in=ids)
        return sorted(qs, key=lambda u: ids.index(u.id))

    tq = TieredQueryset(base_qs, data_qs_fn)

    assert tq.count() == 5

    # Single item access
    first_user = tq[0]
    assert first_user.username == users[0].username

    # Slice access
    sliced = tq[1:3]
    assert [u.username for u in sliced] == [users[1].username, users[2].username]

    # Iteration returns all
    all_users = list(tq)
    assert [u.username for u in all_users] == [u.username for u in users]

    # Order_by works
    tq.order_by("-id")
    desc_users = list(tq[:2])
    expected = list(User.objects.order_by("-id")[:2])
    assert [u.id for u in desc_users] == [u.id for u in expected]

    # Empty slice works
    assert tq[100:105] == []


@pytest.mark.django_db
@pytest.mark.parametrize(
    "referring_url, should_persist",
    [
        ("deliver_tab", True),
        ("/somewhere-else", False),
    ],
)
def test_tab_param_persistence(rf, opportunity, organization, referring_url, should_persist):
    tab_a_url = reverse("opportunity:worker_deliver", args=(organization.slug, opportunity.opportunity_id))
    tab_b_url = reverse("opportunity:worker_payments", args=(organization.slug, opportunity.opportunity_id))

    # Step 1: Visit tab A with GET params from any non-tab page
    request_a = rf.get(tab_a_url, {"status": "active"}, HTTP_REFERER="/anywhere-else")
    request_a.session = {}
    view = WorkerPaymentsView()
    view.request = request_a
    _ = view.get_tabs(organization.slug, opportunity)
    assert "worker_tab_params:payments" in request_a.session

    # Step 2: Go to tab B, with referrer varying
    if referring_url == "deliver_tab":
        referrer = tab_a_url
    else:
        referrer = referring_url

    request_b = rf.get(tab_b_url, HTTP_REFERER=referrer)
    request_b.session = request_a.session
    view.request = request_b
    tabs_b = view.get_tabs(organization.slug, opportunity)

    tab_a_link = [t["url"] for t in tabs_b if t["key"] == "payments"][0]

    if should_persist:
        assert "status=active" in tab_a_link
    else:
        assert "status=active" not in tab_a_link


@mock.patch("commcare_connect.opportunity.views.send_event_to_ga")
class TestDeleteUserInvites:
    @pytest.fixture(autouse=True)
    def setup_invites(self, organization, opportunity, org_user_member, client):
        self.client = client

        self.not_found_invites = UserInviteFactory.create_batch(
            2, opportunity=opportunity, status=UserInviteStatus.not_found
        )
        self.invited_invite = UserInviteFactory(opportunity=opportunity, status=UserInviteStatus.invited)
        self.accepted_invite = UserInviteFactory(opportunity=opportunity, status=UserInviteStatus.accepted)

        self.url = reverse("opportunity:delete_user_invites", args=(organization.slug, opportunity.id))
        self.client.force_login(org_user_member)

        self.expected_redirect = reverse("opportunity:worker_list", args=(organization.slug, opportunity.id))

    @pytest.mark.parametrize(
        "test_case,data,expected_status,expected_count,check_redirect",
        [
            ("single_valid_id", lambda self: {"user_invite_ids": [self.not_found_invites[0].id]}, 200, 3, True),
            (
                "multiple_mixed_status",
                lambda self: {
                    "user_invite_ids": [
                        self.not_found_invites[0].id,
                        self.not_found_invites[1].id,
                        self.invited_invite.id,  # Should remain (wrong status)
                        self.accepted_invite.id,  # Should remain (wrong status)
                    ]
                },
                200,
                1,
                True,
            ),
            ("nonexistent_ids", lambda self: {"user_invite_ids": [99999, 88888]}, 200, 4, True),
            ("no_ids_provided", lambda self: {}, 400, 4, False),
            ("empty_ids_list", lambda self: {"user_invite_ids": []}, 400, 4, False),
        ],
    )
    def test_delete_invites(self, mock_send_event, test_case, data, expected_status, expected_count, check_redirect):
        response = self.client.post(self.url, data=data(self))
        assert response.status_code == expected_status

        if check_redirect:
            assert response.headers["HX-Redirect"] == self.expected_redirect

        assert UserInvite.objects.count() == expected_count

    def test_messages(self, mock_send_event):
        response = self.client.post(
            self.url,
            data={"user_invite_ids": [self.not_found_invites[0].id, self.invited_invite.id, self.accepted_invite.id]},
        )
        assert response.status_code == 200
        messages = list(get_messages(response.wsgi_request))
        assert len(messages) == 2
        assert str(messages[0]) == "Successfully deleted 2 invite(s)."
        assert str(messages[1]) == "Cannot delete 1 invite(s). Accepted invites cannot be deleted."


@mock.patch("commcare_connect.opportunity.views.send_event_to_ga")
@pytest.mark.django_db
class TestResendUserInvites:
    @pytest.fixture(autouse=True)
    def setup_invites(self, organization, opportunity, org_user_admin, client):
        self.organization = organization
        self.opportunity = opportunity
        self.client = client
        PaymentUnitFactory(opportunity=opportunity)

        self.user1 = UserFactory(phone_number="1234567890")
        self.user2 = UserFactory(phone_number="0987654321")

        self.access1 = OpportunityAccessFactory(user=self.user1, opportunity=opportunity)
        self.access2 = OpportunityAccessFactory(user=self.user2, opportunity=opportunity)

        self.recent_invite = UserInviteFactory(
            opportunity=opportunity,
            phone_number=self.user1.phone_number,
            opportunity_access=self.access1,
            status=UserInviteStatus.invited,
            notification_date=now() - timedelta(hours=12),
        )

        self.old_invite = UserInviteFactory(
            opportunity=opportunity,
            phone_number=self.user2.phone_number,
            opportunity_access=self.access2,
            status=UserInviteStatus.sms_delivered,
            notification_date=now() - timedelta(days=2),
        )

        self.not_found_invite = UserInviteFactory(
            opportunity=opportunity,
            phone_number="1111111111",
            status=UserInviteStatus.not_found,
            opportunity_access=None,
        )

        self.url = reverse("opportunity:resend_user_invites", args=(organization.slug, opportunity.id))
        self.client.force_login(org_user_admin)
        self.expected_redirect = reverse("opportunity:worker_list", args=(organization.slug, opportunity.id))

    @mock.patch("commcare_connect.opportunity.tasks.invite_user.delay")
    @mock.patch("commcare_connect.opportunity.tasks.send_message")
    @mock.patch("commcare_connect.opportunity.tasks.send_sms")
    def test_success(self, mock_send_sms, mock_send_message, mock_invite_user, mock_send_event):
        mock_sms_response = mock.Mock()
        mock_sms_response.sid = 1
        mock_send_sms.return_value = mock_sms_response

        def call_task_directly(user_id, access_pk):
            invite_user(user_id, access_pk)

        mock_invite_user.side_effect = call_task_directly
        response = self.client.post(self.url, data={"user_invite_ids": [self.old_invite.id]})

        self.old_invite.refresh_from_db()
        assert response.status_code == 200
        assert response.headers["HX-Redirect"] == self.expected_redirect

        messages = list(get_messages(response.wsgi_request))
        assert len(messages) == 1
        assert str(messages[0]) == "Successfully resent 1 invite(s)."
        assert self.old_invite.status == UserInviteStatus.invited
        assert self.old_invite.notification_date is not None

        sms_body = mock_send_sms.call_args.args[1]
        expected_path = reverse("users:invite_redirect", args=(self.access2.opportunity.opportunity_id,))
        assert expected_path in sms_body
        mock_send_message.assert_not_called()

    def test_no_user_ids(self, mock_send_event):
        response = self.client.post(self.url, data={})
        assert response.status_code == 400

    @mock.patch("commcare_connect.opportunity.tasks.invite_user.delay")
    def test_recent_invite_not_resent(self, mock_invite_user, mock_send_event):
        response = self.client.post(self.url, data={"user_invite_ids": [self.recent_invite.id]})

        assert response.status_code == 200
        mock_invite_user.assert_not_called()
        messages = list(get_messages(response.wsgi_request))
        assert len(messages) == 1
        assert str(messages[0]) == (
            "The following invites were skipped, as they were sent in the last 24 hours: "
            f"{self.recent_invite.phone_number}"
        )

    @mock.patch("commcare_connect.opportunity.views.fetch_users")
    def test_not_found_invite_still_not_found(self, mock_fetch_users, mock_send_event):
        mock_fetch_users.return_value = []
        response = self.client.post(self.url, data={"user_invite_ids": [self.not_found_invite.id]})

        assert response.status_code == 200
        mock_fetch_users.assert_called_once_with(set({self.not_found_invite.phone_number}))
        messages = list(get_messages(response.wsgi_request))
        assert len(messages) == 1
        assert str(messages[0]) == (
            "The following invites were skipped, as they are not registered on "
            f"PersonalID: {self.not_found_invite.phone_number}"
        )

    @mock.patch("commcare_connect.opportunity.views.update_user_and_send_invite")
    @mock.patch("commcare_connect.opportunity.views.fetch_users")
    def test_not_found_invite_with_found_user(self, mock_fetch_users, mock_update_and_send, mock_send_event):
        mock_user = ConnectIdUser(
            name="New User",
            username="newuser",
            phone_number=self.not_found_invite.phone_number,
        )
        mock_fetch_users.return_value = [mock_user]
        response = self.client.post(self.url, data={"user_invite_ids": [self.not_found_invite.id]})

        assert response.status_code == 200
        assert response.headers["HX-Redirect"] == self.expected_redirect
        mock_update_and_send.assert_called_once_with(mock_user, self.opportunity.id)

    @mock.patch("commcare_connect.opportunity.views.update_user_and_send_invite")
    @mock.patch("commcare_connect.opportunity.views.fetch_users")
    def test_org_member_can_resend_invite(
        self, mock_fetch_users, mock_update_and_send, mock_send_event, org_user_member
    ):
        mock_user = ConnectIdUser(
            name="New User",
            username="newuser",
            phone_number=self.not_found_invite.phone_number,
        )
        mock_fetch_users.return_value = [mock_user]

        self.client.force_login(org_user_member)
        response = self.client.post(self.url, data={"user_invite_ids": [self.not_found_invite.id]})

        assert response.status_code == 200
        assert response.headers["HX-Redirect"] == self.expected_redirect


@pytest.mark.django_db
class TestFetchAttachmentView:
    def test_user_without_org_membership_cannot_fetch(self, user, organization, client):
        url = reverse("opportunity:fetch_attachment", args=(organization.slug, "1", "some-blob-id"))
        client.force_login(user)

        response = client.get(url)
        assert response.status_code == 404

    def test_user_cannot_fetch_another_org_opportunity_blob(self, org_user_member, organization, client):
        different_org = OrganizationFactory()  # Different organization
        visit = UserVisitFactory(opportunity__organization=different_org)
        blob_meta = BlobMetaFactory(parent_id=visit.xform_id)

        url = reverse(
            "opportunity:fetch_attachment", args=(organization.slug, visit.opportunity.id, blob_meta.blob_id)
        )
        client.force_login(org_user_member)

        response = client.get(url)
        assert response.status_code == 404

    def test_user_cannot_fetch_blob_from_different_opportunity_on_another_org(
        self, org_user_member, organization, client
    ):
        different_org = OrganizationFactory()  # Different organization
        visit = UserVisitFactory(opportunity__organization=organization)
        other_visit = UserVisitFactory(opportunity__organization=different_org)
        blob_meta = BlobMetaFactory(parent_id=other_visit.xform_id)

        url = reverse(
            "opportunity:fetch_attachment", args=(organization.slug, visit.opportunity.id, blob_meta.blob_id)
        )
        client.force_login(org_user_member)

        response = client.get(url)
        assert response.status_code == 404

    @mock.patch.object(StorageHandler, "__getitem__")
    def test_user_cannot_fetch_blob_from_different_opportunity_same_org(
        self, storage_handler_getitem_mock, org_user_member, organization, client
    ):
        opp_a = OpportunityFactory(organization=organization)
        opp_b = OpportunityFactory(organization=organization)

        visit_b = UserVisitFactory(opportunity=opp_b)
        blob_meta = BlobMetaFactory(parent_id=visit_b.xform_id)

        # Try to fetch blob of a different opportunity
        url = reverse("opportunity:fetch_attachment", args=(organization.slug, opp_a.id, blob_meta.blob_id))
        client.force_login(org_user_member)

        response = client.get(url)
        assert response.status_code == 404
        storage_handler_getitem_mock.assert_not_called()

    def test_viewer_can_fetch(self, organization, client):
        viewer = MembershipFactory(organization=organization, role="viewer").user
        visit = UserVisitFactory(opportunity__organization=organization)
        blob_meta = BlobMetaFactory(parent_id=visit.xform_id, content_type="image/jpeg")
        storages["default"].save(blob_meta.blob_id, ContentFile(b"imagebytes"))

        url = reverse(
            "opportunity:fetch_attachment", args=(organization.slug, visit.opportunity.id, blob_meta.blob_id)
        )
        client.force_login(viewer)

        response = client.get(url)
        assert response.status_code == 200
        assert b"".join(response.streaming_content) == b"imagebytes"

    def test_user_cannot_fetch_opp(self, org_user_member, organization, client):
        opp = OpportunityFactory()
        opp.program.organization = opp.organization
        opp.program.save()

        visit = UserVisitFactory(opportunity=opp)
        blob_meta = BlobMetaFactory(parent_id=visit.xform_id)

        url = reverse("opportunity:fetch_attachment", args=(organization.slug, opp.id, blob_meta.blob_id))
        client.force_login(org_user_member)

        response = client.get(url)
        assert response.status_code == 404

    @mock.patch.object(StorageHandler, "__getitem__")
    def test_user_can_fetch_opp(self, storage_handler_getitem_mock, org_user_member, organization, client):
        opp = OpportunityFactory(organization=organization)
        opp.program.organization = organization
        opp.program.save()

        visit = UserVisitFactory(opportunity=opp)
        blob_meta = BlobMetaFactory(parent_id=visit.xform_id)

        url = reverse("opportunity:fetch_attachment", args=(organization.slug, opp.id, blob_meta.blob_id))
        client.force_login(org_user_member)

        response = client.get(url)
        assert response.status_code == 200
        storage_handler_getitem_mock.assert_called_once()

    @mock.patch.object(StorageHandler, "__getitem__")
    def test_user_can_fetch_blob_from_inaccessibility_request(
        self, storage_handler_getitem_mock, org_user_member, organization, client, opportunity
    ):
        inacc_request = WorkAreaInaccessibilityRequestFactory(
            work_area__opportunity=opportunity,
        )
        blob_meta = BlobMetaFactory(parent_id=inacc_request.xform_id)

        url = reverse(
            "opportunity:fetch_attachment",
            args=(organization.slug, opportunity.id, blob_meta.blob_id),
        )
        client.force_login(org_user_member)

        response = client.get(url)
        assert response.status_code == 200
        storage_handler_getitem_mock.assert_called_once()

    @mock.patch.object(StorageHandler, "__getitem__")
    def test_cannot_fetch_inaccessibility_blob_for_different_opportunity(
        self, storage_handler_getitem_mock, org_user_member, organization, client
    ):
        other_opp_inacc_request = WorkAreaInaccessibilityRequestFactory()
        blob_meta = BlobMetaFactory(parent_id=other_opp_inacc_request.xform_id)

        my_opportunity = OpportunityFactory(organization=organization)
        url = reverse(
            "opportunity:fetch_attachment",
            args=(organization.slug, my_opportunity.id, blob_meta.blob_id),
        )
        client.force_login(org_user_member)

        response = client.get(url)
        assert response.status_code == 404
        storage_handler_getitem_mock.assert_not_called()


def test_views_use_opportunity_decorator_or_mixin():
    """
    Ensure all views in the opportunity module use the
    @opportunity_required decorator or the OpportunityObjectMixin,
    except explicitly excluded ones.
    The purpose of this test is to prevent new views from being
    added without the necessary authorization checks.
    """
    from commcare_connect.opportunity.views import OpportunityObjectMixin

    def unwrap_view(func):
        """Recursively unwrap all decorators."""
        while hasattr(func, "__wrapped__"):
            func = func.__wrapped__
        return func

    def collect_views():
        """Return both function-based and class-based views from opportunity URLs."""
        resolver = get_resolver("commcare_connect.opportunity.urls")
        function_views = []
        class_views = []

        def collect_patterns(patterns):
            for pattern in patterns:
                if hasattr(pattern, "url_patterns"):  # included URLConf
                    collect_patterns(pattern.url_patterns)
                else:
                    view = pattern.callback
                    pattern_name = getattr(pattern, "name", None)

                    if not pattern_name:
                        continue

                    if hasattr(view, "view_class"):
                        class_views.append(
                            {
                                "url": str(pattern.pattern),
                                "name": pattern_name,
                                "view_class": view.view_class,
                                "class_name": view.view_class.__name__,
                            }
                        )
                    else:
                        original = unwrap_view(view)
                        if not inspect.isclass(original):
                            function_views.append(
                                {
                                    "url": str(pattern.pattern),
                                    "name": pattern_name,
                                    "function": view,
                                    "function_name": original.__name__,
                                }
                            )

        collect_patterns(resolver.url_patterns)
        return function_views, class_views

    def has_opportunity_decorator(func):
        return getattr(func, "_has_opportunity_required_decorator", False)

    def has_opportunity_object_mixin(view_class):
        """Check if a class-based view uses OpportunityObjectMixin."""
        return issubclass(view_class, OpportunityObjectMixin)

    # Exclusion lists with explanations
    function_excluded = {
        "export_status",  # Uses task_id parameter, and similar check is applied directly in code.
        "download_export",  # Uses task_id parameter, and similar check is applied directly in code.
        "render_payment_import_progress",  # Uses task_id parameter, and similar check is applied directly in code.
        "add_api_key",  # API key management, no opportunity context needed
    }

    class_excluded = {
        "OpportunityList",  # OpportunityList - lists all opportunities, doesn't operate on specific one
    }

    function_views, class_views = collect_views()

    # Check function-based views
    missing_function_decorator = [
        v
        for v in function_views
        if v["function_name"] not in function_excluded and not has_opportunity_decorator(v["function"])
    ]

    # Check class-based views that operate on opportunities
    missing_mixin = [
        v
        for v in class_views
        if (v["class_name"] not in class_excluded and not has_opportunity_object_mixin(v["view_class"]))
    ]

    # Build error messages
    errors = []

    if missing_function_decorator:
        errors.extend(
            [
                "The following function-based views are missing the `opportunity_required` decorator:",
                *[f"  - {v['name']} ({v['function_name']}) at URL: {v['url']}" for v in missing_function_decorator],
                "All function-based views that operate on opportunities must use `opportunity_required` "
                "decorator. If this view is intentionally excluded, "
                "please add it to the exclusion list (in variable `function_excluded`) in this test.",
            ]
        )

    if missing_mixin:
        if errors:
            errors.append("")  # Add empty line between sections
        errors.extend(
            [
                "The following class-based views are missing the `OpportunityObjectMixin`:",
                *[f"  - {v['name']} ({v['class_name']}) at URL: {v['url']}" for v in missing_mixin],
                "All class-based views that operate on opportunities must inherit from `OpportunityObjectMixin`. "
                "If this view is intentionally excluded, "
                "please add it to the exclusion list (in variable `class_excluded`) in this test.",
            ]
        )

    if errors:
        pytest.fail("\n".join(errors))


@pytest.mark.django_db
class BaseTestInvoiceView:
    @pytest.fixture
    def setup_invoice(self, organization, org_user_member):
        program = ProgramFactory(organization=organization, budget=10000)
        opportunity = OpportunityFactory(
            program=program,
            organization=organization,
        )
        invoice = PaymentInvoiceFactory(
            opportunity=opportunity,
            service_delivery=True,
            start_date=date(2025, 10, 1),
            end_date=date(2025, 10, 31),
            amount=150.50,
            amount_usd=100.33,
            invoice_number="INV-001",
            date=date(2025, 11, 1),
        )

        return {
            "opportunity": opportunity,
            "invoice": invoice,
            "user": org_user_member,
        }


@pytest.mark.django_db
class TestInvoiceReviewView(BaseTestInvoiceView):
    def test_get_invoice_review_view_success(self, client, setup_invoice):
        invoice = setup_invoice["invoice"]
        opportunity = setup_invoice["opportunity"]
        user = setup_invoice["user"]

        client.force_login(user)
        url = reverse(
            "opportunity:invoice_review",
            args=(opportunity.organization.slug, opportunity.opportunity_id, invoice.payment_invoice_id),
        )
        response = client.get(url)

        assert response.status_code == 200
        assert "form" in response.context
        assert response.context["opportunity"].id == opportunity.id
        assert response.context["is_service_delivery"] is True

        path = response.context["path"]
        assert len(path) == 4
        assert path[0]["title"] == "Opportunities"
        assert path[1]["title"] == opportunity.name
        assert path[2]["title"] == "Invoices"
        assert path[3]["title"] == "Review Service Delivery Invoice"

    def test_invoice_not_found(self, client, setup_invoice):
        opportunity = setup_invoice["opportunity"]
        user = setup_invoice["user"]

        client.force_login(user)
        url = reverse(
            "opportunity:invoice_review",
            args=(opportunity.organization.slug, opportunity.opportunity_id, uuid4()),
        )
        response = client.get(url)
        assert response.status_code == 404

    def test_invoice_wrong_opportunity(self, client, setup_invoice, organization):
        invoice = setup_invoice["invoice"]
        user = setup_invoice["user"]

        program = ProgramFactory(organization=organization, budget=10000)
        other_opportunity = OpportunityFactory(
            program=program,
            organization=organization,
        )
        PaymentUnitFactory(opportunity=other_opportunity)

        client.force_login(user)
        url = reverse(
            "opportunity:invoice_review",
            args=(organization.slug, other_opportunity.opportunity_id, invoice.payment_invoice_id),
        )
        response = client.get(url)

        assert response.status_code == 404

    def test_form_is_readonly(self, client, setup_invoice):
        invoice = setup_invoice["invoice"]
        opportunity = setup_invoice["opportunity"]
        user = setup_invoice["user"]
        url = reverse(
            "opportunity:invoice_review",
            args=(opportunity.organization.slug, opportunity.opportunity_id, invoice.payment_invoice_id),
        )
        client.force_login(user)

        def assert_readonly_form(response):
            form = response.context["form"]
            assert form.read_only is True
            for field_name, field in form.fields.items():
                if field_name in ("description", "usd_currency"):
                    assert not field.disabled, f"Field {field_name} should not be disabled"
                else:
                    assert field.disabled, f"Field {field_name} should be disabled"

        response = client.get(url)
        assert_readonly_form(response)

    def test_custom_invoice_no_line_items(self, client, setup_invoice):
        opportunity = setup_invoice["opportunity"]
        user = setup_invoice["user"]
        custom_invoice = PaymentInvoiceFactory(
            opportunity=opportunity,
            service_delivery=False,
            amount=200.00,
            invoice_number="CUSTOM-001",
            date=date(2025, 11, 1),
        )

        client.force_login(user)
        url = reverse(
            "opportunity:invoice_review",
            args=(opportunity.organization.slug, opportunity.opportunity_id, custom_invoice.payment_invoice_id),
        )
        response = client.get(url)

        form = response.context["form"]
        assert form.line_items_table is None
        assert response.context["line_item_count"] is None

    def test_unauthorized_user_cannot_access(self, client, setup_invoice):
        invoice = setup_invoice["invoice"]
        opportunity = setup_invoice["opportunity"]
        unauthorized_user = UserFactory()

        client.force_login(unauthorized_user)
        url = reverse(
            "opportunity:invoice_review",
            args=(opportunity.organization.slug, opportunity.opportunity_id, invoice.payment_invoice_id),
        )
        response = client.get(url)

        # Should redirect (permission denied) or return 403/404
        assert response.status_code in [302, 403, 404]

    def test_uses_automated_payment_invoice_form(self, client, setup_invoice):
        invoice = setup_invoice["invoice"]
        opportunity = setup_invoice["opportunity"]
        user = setup_invoice["user"]

        client.force_login(user)
        url = reverse(
            "opportunity:invoice_review",
            args=(opportunity.organization.slug, opportunity.opportunity_id, invoice.payment_invoice_id),
        )
        response = client.get(url)
        form = response.context["form"]
        assert isinstance(form, AutomatedPaymentInvoiceForm)


@pytest.mark.parametrize(
    "invoice_number, expected",
    [
        ("ABC123", "invoice_ABC123.pdf"),
        ("INV-2026.01", "invoice_INV-2026.01.pdf"),
        # A hand-entered number would otherwise close the quoted Content-Disposition filename.
        ('A"B', "invoice_AB.pdf"),
        ("../../etc/passwd", "invoice_....etcpasswd.pdf"),
        ("INV 42", "invoice_INV_42.pdf"),
    ],
)
def test_invoice_pdf_filename(invoice_number, expected):
    assert invoice_pdf_filename(PaymentInvoice(invoice_number=invoice_number)) == expected


@pytest.mark.django_db
class TestDownloadInvoiceLineItemsView(BaseTestInvoiceView):
    @pytest.mark.parametrize(
        "start_date, end_date",
        [
            ("2026-10-01", "2026-11-02/"),
            ("not-a-date", "2026-11-02"),
            ("2026-13-01", "2026-11-02"),
        ],
    )
    def test_invalid_date_format_returns_bad_request(self, client, setup_invoice, start_date, end_date):
        opportunity = setup_invoice["opportunity"]
        client.force_login(setup_invoice["user"])
        url = reverse(
            "opportunity:download_invoice_line_items",
            args=(opportunity.organization.slug, opportunity.opportunity_id),
        )
        response = client.get(url, {"start_date": start_date, "end_date": end_date})

        assert response.status_code == HTTPStatus.BAD_REQUEST


@pytest.mark.django_db
class TestDownloadInvoiceView(BaseTestInvoiceView):
    @staticmethod
    def _url(opportunity, invoice_id):
        return reverse(
            "opportunity:download_invoice",
            args=(opportunity.organization.slug, opportunity.opportunity_id, invoice_id),
        )

    def _send_request(self, client, user, opportunity, invoice_id):
        client.force_login(user)
        url = self._url(opportunity, invoice_id)
        return client.get(url)

    def test_successful_download(self, client, setup_invoice):
        invoice = setup_invoice["invoice"]
        opportunity = setup_invoice["opportunity"]
        user = setup_invoice["user"]

        response = self._send_request(client, user, opportunity, invoice.payment_invoice_id)

        assert response.status_code == 200
        assert response.headers["Content-Type"] == "application/pdf"
        expected_disposition = f'attachment; filename="invoice_{invoice.invoice_number}.pdf"'
        assert response.headers["Content-Disposition"] == expected_disposition

    def test_missing_invoice(self, client, setup_invoice):
        opportunity = setup_invoice["opportunity"]
        user = setup_invoice["user"]

        response = self._send_request(client, user, opportunity, uuid4())

        assert response.status_code == 404
        assert "No PaymentInvoice matches the given query." in str(response.content)

    def test_context_includes_service_summary_lines(self, client, setup_invoice):
        invoice = setup_invoice["invoice"]
        opportunity = setup_invoice["opportunity"]
        user = setup_invoice["user"]

        response = self._send_request(client, user, opportunity, invoice.payment_invoice_id)

        assert response.status_code == 200
        summary_lines = response.context["service_summary_lines"]
        assert len(summary_lines) == 1
        assert summary_lines[0].amount_local == invoice.amount

    def test_context_includes_service_summary_lines_for_custom_invoice(self, client, setup_invoice):
        opportunity = setup_invoice["opportunity"]
        user = setup_invoice["user"]
        custom_invoice = PaymentInvoiceFactory(
            opportunity=opportunity,
            service_delivery=False,
            amount=200.00,
            invoice_number="CUSTOM-001",
            date=date(2025, 11, 1),
        )

        response = self._send_request(client, user, opportunity, custom_invoice.payment_invoice_id)

        assert response.status_code == 200
        summary_lines = response.context["service_summary_lines"]
        assert len(summary_lines) == 1
        assert summary_lines[0].amount_local == custom_invoice.amount

    def test_context_invoice_exposes_both_certifications_once_approved(self, client, setup_invoice):
        invoice = setup_invoice["invoice"]
        opportunity = setup_invoice["opportunity"]
        user = setup_invoice["user"]

        with pghistory.context(username="nm_user", user_email="nm@example.com"):
            invoice.status = InvoiceStatus.PENDING_PM_REVIEW
            invoice.save(update_fields=["status"])
        with pghistory.context(username=user.username, user_email=user.email):
            invoice.status = InvoiceStatus.READY_TO_PAY
            invoice.save(update_fields=["status"])

        response = self._send_request(client, user, opportunity, invoice.payment_invoice_id)

        assert response.status_code == 200
        context_invoice = response.context["invoice"]
        assert context_invoice.nm_certification["name"] == "nm@example.com"
        assert context_invoice.pm_certification["name"] == f"{user.name} ({user.email})"

    def test_context_invoice_has_no_certifications_when_not_yet_reviewed(self, client, setup_invoice):
        invoice = setup_invoice["invoice"]
        opportunity = setup_invoice["opportunity"]
        user = setup_invoice["user"]

        response = self._send_request(client, user, opportunity, invoice.payment_invoice_id)

        assert response.status_code == 200
        context_invoice = response.context["invoice"]
        assert context_invoice.nm_certification is None
        assert context_invoice.pm_certification is None


class TestAddPaymentUnitView:
    def test_org_amount_field_visible_for_opportunity(self, client):
        pm_opportunity = OpportunityFactory()
        organization = pm_opportunity.program.organization
        organization.program_manager = True
        organization.save()

        user = UserFactory()
        MembershipFactory(user=user, organization=organization, role="admin")

        client.force_login(user)

        url = reverse("opportunity:add_payment_unit", args=(organization.slug, pm_opportunity.id))
        response = client.get(url)

        assert response.status_code == 200
        content = response.content.decode()
        assert "org_amount" in content
        assert 'name="org_amount"' in content

    def test_add_payment_unit_form_with_opportunity(self, client):
        pm_opportunity = OpportunityFactory()
        organization = pm_opportunity.program.organization
        organization.program_manager = True
        organization.save()

        deliver_unit = DeliverUnitFactory(app=pm_opportunity.deliver_app, payment_unit=None)

        user = UserFactory()
        MembershipFactory(user=user, organization=organization, role="admin")

        client.force_login(user)
        url = reverse("opportunity:add_payment_units", args=(organization.slug, pm_opportunity.id))

        form_data = {
            "name": "Test Payment Unit",
            "description": "Test Description",
            "amount": 100,
            "org_amount": 50,
            "max_total": 10,
            "max_daily": 2,
            "required_deliver_units": [deliver_unit.id],
            "optional_deliver_units": [],
            "payment_units": [],
        }
        client.post(url, data=form_data)

        payment_unit = PaymentUnit.objects.get(opportunity=pm_opportunity, name="Test Payment Unit")
        assert payment_unit.org_amount == 50


@pytest.mark.django_db
class TestEditPaymentUnit:
    def _url(self, org_slug, opp_id, payment_unit_id):
        return reverse("opportunity:edit_payment_unit", args=(org_slug, opp_id, payment_unit_id))

    @pytest.mark.parametrize(
        "org_fixture, user_fixture, expected",
        [
            ("organization", "org_user_member", HTTPStatus.NOT_FOUND),
            ("program_manager_org", "program_manager_org_user_admin", HTTPStatus.OK),
        ],
    )
    def test_only_program_managers_can_edit(
        self, request, client, pm_opportunity, org_fixture, user_fixture, expected
    ):
        org = request.getfixturevalue(org_fixture)
        payment_unit = PaymentUnitFactory(opportunity=pm_opportunity)
        DeliverUnitFactory(app=pm_opportunity.deliver_app, payment_unit=payment_unit)
        client.force_login(request.getfixturevalue(user_fixture))
        response = client.get(self._url(org.slug, pm_opportunity.opportunity_id, payment_unit.payment_unit_id))
        assert response.status_code == expected


@pytest.mark.django_db
@pytest.mark.parametrize("optional", [False, True])
def test_link_deliver_units(opportunity, optional):
    unattached = DeliverUnitFactory(app=opportunity.deliver_app, payment_unit=None, optional=not optional)
    payment_unit = PaymentUnitFactory(opportunity=opportunity)
    selected = [str(unattached.id)]

    link_deliver_units(payment_unit, [] if optional else selected, selected if optional else [])

    unattached.refresh_from_db()
    assert (unattached.payment_unit, unattached.optional) == (payment_unit, optional)


@pytest.mark.django_db
def test_update_invoice_invoice_ticket_link_restricted_access(
    client, program_manager_org, program_manager_org_user_member
):
    invoice, opportunity = _setup_data_for_invoice_ticket_link_update(program_manager_org)
    assert invoice.invoice_ticket_link is None

    url = _update_invoice_invoice_ticket_link_url(program_manager_org, opportunity, invoice)

    client.force_login(program_manager_org_user_member)
    response = client.post(url, data={"invoice_ticket_link": "https://www.home.com"})
    assert response.status_code == HTTPStatus.NOT_FOUND

    invoice.refresh_from_db()
    assert invoice.invoice_ticket_link is None


@pytest.mark.django_db
@pytest.mark.parametrize("party", ["program_org", "funder", "supervisor"])
def test_update_invoice_invoice_ticket_link_access(party, client, program_manager_org):
    """Every relationship that reaches the opportunity may set the link."""
    invoice, opportunity = _setup_data_for_invoice_ticket_link_update(program_manager_org)
    assert invoice.invoice_ticket_link is None

    acting_org = _program_side_org(party, opportunity, program_manager_org)
    _act_as_admin_of(client, acting_org)
    url = _update_invoice_invoice_ticket_link_url(acting_org, opportunity, invoice)

    response = client.post(url, data={"invoice_ticket_link": "https://www.home.com"})
    assert response.status_code == HTTPStatus.FOUND
    assert response.url == _invoice_review_url(acting_org, opportunity, invoice)
    messages = list(get_messages(response.wsgi_request))
    assert len(messages) == 1
    assert str(messages[0]) == "Invoice ticket link saved!"

    invoice.refresh_from_db()
    assert invoice.invoice_ticket_link == "https://www.home.com"


@pytest.mark.django_db
def test_update_invoice_invoice_ticket_link_failure(client, program_manager_org):
    invoice, opportunity = _setup_data_for_invoice_ticket_link_update(program_manager_org)
    _act_as_admin_of(client, program_manager_org)
    url = _update_invoice_invoice_ticket_link_url(program_manager_org, opportunity, invoice)

    response = client.post(url, data={"invoice_ticket_link": "https://www."})
    assert response.status_code == HTTPStatus.FOUND
    assert response.url == _invoice_review_url(program_manager_org, opportunity, invoice)
    messages = list(get_messages(response.wsgi_request))
    assert len(messages) == 1
    assert str(messages[0]) == "Error: * invoice_ticket_link\n  * Enter a valid URL."


@pytest.mark.django_db
@pytest.mark.parametrize(
    "existing_link, expected_message, expected_link",
    [
        (None, "Enter a ticket link.", None),
        ("https://www.home.com", "Invoice ticket link removed!", ""),
    ],
)
def test_update_invoice_invoice_ticket_link_empty(
    existing_link, expected_message, expected_link, client, program_manager_org
):
    invoice, opportunity = _setup_data_for_invoice_ticket_link_update(program_manager_org)
    invoice.invoice_ticket_link = existing_link
    invoice.save()
    _act_as_admin_of(client, program_manager_org)
    url = _update_invoice_invoice_ticket_link_url(program_manager_org, opportunity, invoice)

    response = client.post(url, data={"invoice_ticket_link": ""})
    assert response.status_code == HTTPStatus.FOUND
    messages = list(get_messages(response.wsgi_request))
    assert [str(m) for m in messages] == [expected_message]

    invoice.refresh_from_db()
    assert invoice.invoice_ticket_link == expected_link


def _setup_data_for_invoice_ticket_link_update(pm_org):
    """Delivered by a separate org, so pm_org is the owner org, funder, or supervisor
    here and not also the NM."""
    program = ProgramFactory(organization=pm_org, budget=10000)
    opportunity = OpportunityFactory(program=program, organization=OrganizationFactory())
    return PaymentInvoiceFactory(opportunity=opportunity), opportunity


def _program_side_org(party, opportunity, pm_org):
    """The supervising org has to be set explicitly -- Opportunity.save defaults it to the program's."""
    if party == "program_org":
        return pm_org
    org = OrganizationFactory()
    if party == "funder":
        opportunity.program.funder = org
        opportunity.program.save()
    else:
        opportunity.supervising_organization = org
        opportunity.save()
    return org


def _act_as_admin_of(client, org):
    client.force_login(MembershipFactory(organization=org, role=UserOrganizationMembership.Role.ADMIN).user)


def _update_invoice_invoice_ticket_link_url(org, opportunity, invoice):
    return reverse(
        "opportunity:update_invoice_invoice_ticket_link",
        args=(org.slug, opportunity.opportunity_id, invoice.payment_invoice_id),
    )


def _invoice_review_url(org, opportunity, invoice):
    return reverse(
        "opportunity:invoice_review",
        args=(org.slug, opportunity.opportunity_id, invoice.payment_invoice_id),
    )


@pytest.mark.django_db
class TestInvoiceCreateView:
    @pytest.fixture
    def nm_organization(self):
        return OrgWithUsersFactory()

    @pytest.fixture
    def pm_organization(self):
        return ProgramManagerOrgWithUsersFactory()

    @pytest.fixture
    def nm_user_admin(self, nm_organization):
        return nm_organization.memberships.filter(role="admin").first().user

    @pytest.fixture
    def nm_user_member(self, nm_organization):
        return nm_organization.memberships.filter(role="member").first().user

    @pytest.fixture
    def nm_user_viewer(self, nm_organization):
        return MembershipFactory(organization=nm_organization, role=UserOrganizationMembership.Role.VIEWER).user

    @pytest.fixture
    def pm_user_admin(self, pm_organization):
        return pm_organization.memberships.filter(role="admin").first().user

    @pytest.fixture
    def pm_user_member(self, pm_organization):
        return pm_organization.memberships.filter(role="member").first().user

    @pytest.fixture
    def opportunity(self, nm_organization, pm_organization):
        program = ProgramFactory(organization=pm_organization, budget=10000)
        return OpportunityFactory(program=program, organization=nm_organization)

    def _url(self, org, opportunity):
        return reverse("opportunity:invoice_create", args=(org.slug, opportunity.opportunity_id))

    @pytest.mark.parametrize(
        "actor,org_fixture,expected",
        [
            ("nm_user_admin", "nm_organization", HTTPStatus.OK),
            ("nm_user_member", "nm_organization", HTTPStatus.OK),
            ("nm_user_viewer", "nm_organization", HTTPStatus.NOT_FOUND),
            ("pm_user_admin", "pm_organization", HTTPStatus.NOT_FOUND),
            ("pm_user_member", "pm_organization", HTTPStatus.NOT_FOUND),
        ],
    )
    def test_create_invoice_page_access(self, request, client, actor, org_fixture, expected, opportunity):
        client.force_login(request.getfixturevalue(actor))
        org = request.getfixturevalue(org_fixture)
        response = client.get(self._url(org, opportunity))
        assert response.status_code == expected

    def test_pm_org_cannot_submit_create_invoice(self, client, pm_user_admin, pm_organization, opportunity):
        client.force_login(pm_user_admin)
        response = client.post(self._url(pm_organization, opportunity), data={})
        assert response.status_code == HTTPStatus.NOT_FOUND
        assert not opportunity.paymentinvoice_set.exists()

    @pytest.mark.parametrize("invoice_type", ["service_delivery", "custom"])
    def test_create_invoice_page_has_bill_to(self, client, nm_user_admin, nm_organization, opportunity, invoice_type):
        client.force_login(nm_user_admin)
        response = client.get(self._url(nm_organization, opportunity), {"invoice_type": invoice_type})
        assert response.status_code == HTTPStatus.OK
        assert 'name="bill_to"' in response.content.decode()


@pytest.mark.django_db
class TestInvoiceUpdateStatus:
    def _billed_works(self, opportunity, invoice, count=2):
        """`count` works whose only billing is this invoice, as invoicing would leave them."""
        access = OpportunityAccessFactory(opportunity=opportunity)
        payment_unit = PaymentUnitFactory(opportunity=opportunity)
        works = [
            CompletedWorkFactory(
                opportunity_access=access,
                payment_unit=payment_unit,
                saved_approved_count=1,
                invoiced_approved_count=1,
            )
            for _ in range(count)
        ]
        for work in works:
            CompletedWorkInvoiceFactory(invoice=invoice, completed_work=work, billed_count=1)
        return works

    @pytest.fixture
    def nm_organization(self):
        return OrgWithUsersFactory()

    @pytest.fixture
    def pm_organization(self):
        return ProgramManagerOrgWithUsersFactory()

    @pytest.fixture
    def nm_user_admin(self, nm_organization):
        return nm_organization.memberships.filter(role="admin").first().user

    @pytest.fixture
    def pm_user_admin(self, pm_organization):
        return pm_organization.memberships.filter(role="admin").first().user

    def _create_invoice(self, nm_organization, pm_organization, status, invoice_number):
        """
        Helper method to create an invoice for an opportunity.
        Creates a Program (by PM org) with an Opportunity delivered by NM org.
        """
        program = ProgramFactory(organization=pm_organization, budget=10000)
        opportunity = OpportunityFactory(
            program=program,
            organization=nm_organization,
        )
        invoice = PaymentInvoiceFactory(
            opportunity=opportunity,
            status=status,
            service_delivery=True,
            amount=100.00,
            invoice_number=invoice_number,
            date=date(2025, 11, 1),
        )
        return opportunity, invoice

    @mock.patch("commcare_connect.opportunity.views.invoices.send_invoice_submitted_mail")
    def test_nm_submit_to_pm_success(self, mock_mail, client, nm_organization, nm_user_admin, pm_organization):
        opportunity, invoice = self._create_invoice(
            nm_organization, pm_organization, InvoiceStatus.PENDING_NM_REVIEW, "INV-NM-001"
        )

        client.force_login(nm_user_admin)
        url = reverse("opportunity:invoice_update_status", args=(nm_organization.slug, opportunity.id))
        response = client.post(
            url,
            data={
                "invoice_id": invoice.payment_invoice_id,
                "new_status": InvoiceStatus.PENDING_PM_REVIEW,
                "description": "Ready for PM review",
                "attestation": "true",
            },
        )

        assert response.status_code == 204
        invoice.refresh_from_db()
        assert invoice.status == InvoiceStatus.PENDING_PM_REVIEW
        assert invoice.description == "Ready for PM review"

        status_event = invoice.status_events.last()
        assert status_event.pgh_context.metadata["attestation_certified"] is True
        assert status_event.pgh_context.metadata["username"] == nm_user_admin.username
        mock_mail.delay_on_commit.assert_called_once_with(invoice.pk)

    @pytest.mark.parametrize("attestation", [None, "false", "0", ""])
    def test_nm_submit_to_pm_without_attestation_fails(
        self, client, nm_organization, nm_user_admin, pm_organization, attestation
    ):
        opportunity, invoice = self._create_invoice(
            nm_organization, pm_organization, InvoiceStatus.PENDING_NM_REVIEW, "INV-NM-005"
        )

        data = {
            "invoice_id": invoice.payment_invoice_id,
            "new_status": InvoiceStatus.PENDING_PM_REVIEW,
            "description": "Ready for PM review",
        }
        if attestation is not None:
            data["attestation"] = attestation

        client.force_login(nm_user_admin)
        url = reverse("opportunity:invoice_update_status", args=(nm_organization.slug, opportunity.id))
        response = client.post(url, data=data)

        assert response.status_code == 400
        invoice.refresh_from_db()
        assert invoice.status == InvoiceStatus.PENDING_NM_REVIEW

    def test_nm_cancel_invoice_success(self, client, nm_organization, nm_user_admin, pm_organization):
        opportunity, invoice = self._create_invoice(
            nm_organization, pm_organization, InvoiceStatus.PENDING_NM_REVIEW, "INV-NM-002"
        )

        completed_work_1, completed_work_2 = self._billed_works(opportunity, invoice)

        client.force_login(nm_user_admin)
        url = reverse("opportunity:invoice_update_status", args=(nm_organization.slug, opportunity.id))
        response = client.post(
            url,
            data={
                "invoice_id": invoice.payment_invoice_id,
                "new_status": InvoiceStatus.CANCELLED_BY_NM,
                "description": "Cancelled due to errors",
            },
        )

        assert response.status_code == 204
        invoice.refresh_from_db()
        assert invoice.status == InvoiceStatus.CANCELLED_BY_NM
        assert invoice.description == "Cancelled due to errors"

        completed_work_1.refresh_from_db()
        completed_work_2.refresh_from_db()
        assert completed_work_1.invoiced_approved_count == 0
        assert completed_work_2.invoiced_approved_count == 0
        assert not invoice.work_items.exists()

    def test_pm_approve_for_payment_success(self, client, nm_organization, pm_organization, pm_user_admin):
        opportunity, invoice = self._create_invoice(
            nm_organization, pm_organization, InvoiceStatus.PENDING_PM_REVIEW, "INV-PM-001"
        )
        (completed_work,) = self._billed_works(opportunity, invoice, count=1)

        client.force_login(pm_user_admin)
        url = reverse("opportunity:invoice_update_status", args=(pm_organization.slug, opportunity.id))
        response = client.post(
            url,
            data={
                "invoice_id": invoice.payment_invoice_id,
                "new_status": InvoiceStatus.READY_TO_PAY,
                "description": "Approved for payment",
            },
        )

        assert response.status_code == 204
        invoice.refresh_from_db()
        assert invoice.status == InvoiceStatus.READY_TO_PAY
        assert invoice.description == "Approved for payment"
        # Only cancel and reject release line items; approving must leave the billing frozen.
        completed_work.refresh_from_db()
        assert completed_work.invoiced_approved_count == 1
        assert invoice.work_items.count() == 1

    @pytest.mark.parametrize("query", ["", "?month=2025-11"])
    def test_approving_returns_to_the_invoice_page(
        self, client, nm_organization, pm_organization, pm_user_admin, query
    ):
        opportunity, invoice = self._create_invoice(
            nm_organization, pm_organization, InvoiceStatus.PENDING_PM_REVIEW, "INV-PM-004"
        )
        url_args = (pm_organization.slug, opportunity.opportunity_id)

        client.force_login(pm_user_admin)
        response = client.post(
            reverse("opportunity:invoice_update_status", args=url_args) + query,
            data={"invoice_id": invoice.payment_invoice_id, "new_status": InvoiceStatus.READY_TO_PAY},
        )

        invoice_url = reverse("opportunity:invoice_review", args=(*url_args, invoice.payment_invoice_id))
        assert response.headers["HX-Redirect"] == invoice_url + query
        page = client.get(response.headers["HX-Redirect"])
        assert page.context["show_finance_request"] is True
        assert "Invoice INV-PM-004 has been approved and is ready to pay." in page.content.decode()
        assert page.context["invoice_list_url"] == reverse("opportunity:invoice_list", args=url_args) + query

    @pytest.mark.parametrize(
        "status, new_status",
        [
            (InvoiceStatus.PENDING_NM_REVIEW, InvoiceStatus.PENDING_PM_REVIEW),
            (InvoiceStatus.PENDING_NM_REVIEW, InvoiceStatus.CANCELLED_BY_NM),
            (InvoiceStatus.PENDING_PM_REVIEW, InvoiceStatus.REJECTED_BY_PM),
        ],
    )
    def test_other_status_changes_return_to_the_invoice_list(
        self, client, nm_organization, pm_organization, nm_user_admin, pm_user_admin, status, new_status
    ):
        opportunity, invoice = self._create_invoice(nm_organization, pm_organization, status, "INV-005")
        acting_as_pm = new_status == InvoiceStatus.REJECTED_BY_PM
        org, user = (pm_organization, pm_user_admin) if acting_as_pm else (nm_organization, nm_user_admin)
        url_args = (org.slug, opportunity.opportunity_id)

        client.force_login(user)
        response = client.post(
            reverse("opportunity:invoice_update_status", args=url_args) + "?month=2025-11",
            data={"invoice_id": invoice.payment_invoice_id, "new_status": new_status, "attestation": "true"},
        )

        assert response.headers["HX-Redirect"] == (
            reverse("opportunity:invoice_list", args=url_args) + "?month=2025-11"
        )

    def test_pm_reject_invoice_success(self, client, nm_organization, pm_organization, pm_user_admin):
        opportunity, invoice = self._create_invoice(
            nm_organization, pm_organization, InvoiceStatus.PENDING_PM_REVIEW, "INV-PM-002"
        )
        completed_work_1, completed_work_2 = self._billed_works(opportunity, invoice)

        client.force_login(pm_user_admin)
        url = reverse("opportunity:invoice_update_status", args=(pm_organization.slug, opportunity.id))
        response = client.post(
            url,
            data={
                "invoice_id": invoice.payment_invoice_id,
                "new_status": InvoiceStatus.REJECTED_BY_PM,
                "description": "Rejected due to discrepancies",
            },
        )

        assert response.status_code == 204
        invoice.refresh_from_db()
        assert invoice.status == InvoiceStatus.REJECTED_BY_PM
        assert invoice.description == "Rejected due to discrepancies"

        completed_work_1.refresh_from_db()
        completed_work_2.refresh_from_db()
        assert completed_work_1.invoiced_approved_count == 0
        assert completed_work_2.invoiced_approved_count == 0
        assert not invoice.work_items.exists()

    def test_invalid_status_transition(self, client, nm_organization, nm_user_admin, pm_organization):
        opportunity, invoice = self._create_invoice(
            nm_organization, pm_organization, InvoiceStatus.PENDING_NM_REVIEW, "INV-NM-003"
        )

        client.force_login(nm_user_admin)
        url = reverse("opportunity:invoice_update_status", args=(nm_organization.slug, opportunity.id))
        response = client.post(
            url,
            data={
                "invoice_id": invoice.payment_invoice_id,
                "new_status": InvoiceStatus.READY_TO_PAY,
                "description": "Invalid transition",
            },
        )

        assert response.status_code == 400
        assert b"Invalid status transition" in response.content
        invoice.refresh_from_db()
        assert invoice.status == InvoiceStatus.PENDING_NM_REVIEW

    def test_nm_cannot_perform_pm_actions(self, client, nm_organization, nm_user_admin, pm_organization):
        opportunity, invoice = self._create_invoice(
            nm_organization, pm_organization, InvoiceStatus.PENDING_PM_REVIEW, "INV-PM-003"
        )

        client.force_login(nm_user_admin)
        url = reverse("opportunity:invoice_update_status", args=(nm_organization.slug, opportunity.id))
        response = client.post(
            url,
            data={
                "invoice_id": invoice.payment_invoice_id,
                "new_status": InvoiceStatus.READY_TO_PAY,
                "description": "Trying PM action as NM",
            },
        )

        assert response.status_code == 400
        assert b"You do not have permission to perform this action." in response.content
        invoice.refresh_from_db()
        assert invoice.status == InvoiceStatus.PENDING_PM_REVIEW

    def test_pm_cannot_perform_nm_actions(self, client, nm_organization, pm_organization, pm_user_admin):
        opportunity, invoice = self._create_invoice(
            nm_organization, pm_organization, InvoiceStatus.PENDING_NM_REVIEW, "INV-NM-004"
        )

        client.force_login(pm_user_admin)
        url = reverse("opportunity:invoice_update_status", args=(pm_organization.slug, opportunity.id))
        # Try to submit to PM (NM action)
        response = client.post(
            url,
            data={
                "invoice_id": invoice.payment_invoice_id,
                "new_status": InvoiceStatus.PENDING_PM_REVIEW,
                "description": "Trying NM action as PM",
            },
        )

        assert response.status_code == 400
        assert b"You do not have permission to perform this action." in response.content
        invoice.refresh_from_db()
        assert invoice.status == InvoiceStatus.PENDING_NM_REVIEW


@pytest.mark.django_db
class TestVerificationFlagsConfig:
    def url(self, org_slug, opp_id):
        return reverse("opportunity:verification_flags_config", args=(org_slug, opp_id))

    def base_post_data(self):
        return {
            "duplicate": True,
            "gps": True,
            "location": 100,
            "deliver_unit-TOTAL_FORMS": 0,
            "deliver_unit-INITIAL_FORMS": 0,
            "deliver_unit-MIN_NUM_FORMS": 0,
            "deliver_unit-MAX_NUM_FORMS": 0,
            "form_json-TOTAL_FORMS": 1,
            "form_json-INITIAL_FORMS": 0,
            "form_json-MIN_NUM_FORMS": 0,
            "form_json-MAX_NUM_FORMS": 1000,
        }

    @pytest.mark.parametrize(
        "org_fixture, user_fixture, expected",
        [
            ("organization", "org_user_member", HTTPStatus.NOT_FOUND),
            ("program_manager_org", "program_manager_org_user_admin", HTTPStatus.OK),
        ],
    )
    def test_get_is_for_program_managers(self, request, client, pm_opportunity, org_fixture, user_fixture, expected):
        org = request.getfixturevalue(org_fixture)
        client.force_login(request.getfixturevalue(user_fixture))
        response = client.get(self.url(org.slug, pm_opportunity.opportunity_id))
        assert response.status_code == expected

    def test_post_opportunity_as_pm_saves(
        self, client, program_manager_org, program_manager_org_user_admin, pm_opportunity
    ):
        OpportunityVerificationFlagsFactory(opportunity=pm_opportunity)
        client.force_login(program_manager_org_user_admin)
        response = client.post(
            self.url(program_manager_org.slug, pm_opportunity.opportunity_id), data=self.base_post_data()
        )
        assert response.status_code == HTTPStatus.OK
        messages = [m.message for m in get_messages(response.wsgi_request)]
        assert "Verification rules saved successfully." in messages

    def test_post_creates_form_json_rule_for_opp(self, client, program_manager_org, program_manager_org_user_admin):
        client.force_login(program_manager_org_user_admin)

        program = ProgramFactory(organization=program_manager_org)
        nm_org = OrganizationFactory()
        opportunity = OpportunityFactory(organization=nm_org, program=program)

        deliver_unit = DeliverUnitFactory(app=opportunity.deliver_app, payment_unit=None)
        data = self.base_post_data()
        data.update(
            {
                "form_json-0-name": "Rule 1",
                "form_json-0-question_path": "data/answer",
                "form_json-0-question_value": "yes",
                "form_json-0-deliver_unit": [deliver_unit.pk],
            }
        )
        response = client.post(self.url(program_manager_org.slug, opportunity.opportunity_id), data=data)
        assert response.status_code == HTTPStatus.OK
        rule = FormJsonValidationRules.objects.get(opportunity=opportunity)

        assert rule.name == "Rule 1"
        assert rule.question_path == "data/answer"
        assert rule.question_value == "yes"
        assert list(rule.deliver_unit.all()) == [deliver_unit]


@pytest.mark.django_db
class TestDeleteFormJsonRule:
    def url(self, org_slug, opp_id, pk):
        return reverse("opportunity:delete_form_json_rule", args=(org_slug, opp_id, pk))

    def test_delete_form_json_rule_opp_as_non_pm(self, client, organization, org_user_member, pm_opportunity):
        rule = FormJsonValidationRulesFactory(opportunity=pm_opportunity)
        client.force_login(org_user_member)
        response = client.delete(
            self.url(organization.slug, pm_opportunity.opportunity_id, rule.form_json_validation_rules_id)
        )
        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse("opportunity:detail", args=(organization.slug, pm_opportunity.opportunity_id))
        assert FormJsonValidationRules.objects.filter(
            form_json_validation_rules_id=rule.form_json_validation_rules_id
        ).exists()

    def test_delete_form_json_rule_opp_as_pm(
        self, client, program_manager_org, program_manager_org_user_admin, pm_opportunity
    ):
        rule = FormJsonValidationRulesFactory(opportunity=pm_opportunity)
        client.force_login(program_manager_org_user_admin)
        response = client.delete(
            self.url(program_manager_org.slug, pm_opportunity.opportunity_id, rule.form_json_validation_rules_id)
        )
        assert response.status_code == HTTPStatus.OK
        assert not FormJsonValidationRules.objects.filter(
            form_json_validation_rules_id=rule.form_json_validation_rules_id
        ).exists()

    def test_delete_form_json_rule_wrong_http_method(self, client, organization, opportunity, org_user_member):
        rule = FormJsonValidationRulesFactory(opportunity=opportunity)
        client.force_login(org_user_member)
        response = client.post(
            self.url(organization.slug, opportunity.opportunity_id, rule.form_json_validation_rules_id)
        )
        assert response.status_code == HTTPStatus.METHOD_NOT_ALLOWED
        assert FormJsonValidationRules.objects.filter(
            form_json_validation_rules_id=rule.form_json_validation_rules_id
        ).exists()


def test_payment_delete_view(client: Client, opportunity: Opportunity, org_user_admin: User):
    access = OpportunityAccessFactory(opportunity=opportunity)
    payment = PaymentFactory(opportunity_access=access)

    assert Payment.objects.filter(opportunity_access=access).exists()

    with mock.patch(
        "commcare_connect.opportunity.tasks.send_push_notification_task.delay"
    ) as mock_send_push_notification_task:
        client.force_login(org_user_admin)
        url = reverse(
            "opportunity:payment_delete",
            args=(
                opportunity.organization.slug,
                opportunity.opportunity_id,
                access.opportunity_access_id,
                payment.payment_id,
            ),
        )
        response = client.post(url)
        assert response.status_code == 302
        assert not Payment.objects.filter(opportunity_access=access).exists()
        mock_send_push_notification_task.assert_called_once()
        call_args = mock_send_push_notification_task.call_args
        assert call_args.args[0] == [access.user.username]
        assert call_args.kwargs["extra_data"]["opportunity_id"] == str(opportunity.id)
        assert call_args.kwargs["extra_data"]["payment_id"] == str(payment.id)
        assert call_args.kwargs["extra_data"]["opportunity_uuid"] == str(opportunity.opportunity_id)
        assert call_args.kwargs["extra_data"]["payment_uuid"] == str(payment.payment_id)

    response = client.post(url)
    assert response.status_code == 404


@pytest.mark.django_db
class TestSendMessageMobileUsers:
    @pytest.fixture
    def worker(self, opportunity):
        return OpportunityAccessFactory(opportunity=opportunity, accepted=True).user

    @pytest.fixture
    def url(self, client, opportunity, org_user_admin):
        client.force_login(org_user_admin)
        return reverse(
            "opportunity:send_message_mobile_users", args=(opportunity.organization.slug, opportunity.opportunity_id)
        )

    def test_lists_workers(self, client, url, worker):
        response = client.get(url)

        assert response.status_code == 200
        assertContains(response, f"<td>{worker.name}</td>", html=True)
        assertContains(response, f'value="{worker.username}"')

    def test_sends_to_selected(self, client, url, opportunity, worker):
        OpportunityAccessFactory(opportunity=opportunity, accepted=True)

        with mock.patch("commcare_connect.opportunity.views.message_workers") as message_workers:
            response = client.post(url, {"selected_users": [worker.username], "title": "", "body": "Hello"})

        assert response.status_code == 302
        message_workers.assert_called_once_with(opportunity, [worker.username], "", "Hello")

    def test_worker_gone_before_send_shows_error(self, client, url, worker):
        error = WorkersNotFound([worker.username], "No worker with these usernames has accepted this opportunity.")

        with mock.patch("commcare_connect.opportunity.views.message_workers", side_effect=error):
            response = client.post(url, {"selected_users": [worker.username], "body": "Hello"})

        assert response.status_code == 200
        assert response.context["form"].errors["selected_users"] == [error.message]


@pytest.mark.django_db
class TestSuspendUser:
    def url(self, org_slug, opp_id, pk):
        return reverse("opportunity:suspend_user", args=(org_slug, opp_id, pk))

    def test_suspend_as_pm(
        self, client, mobile_user, program_manager_org, program_manager_org_user_admin, pm_opportunity
    ):
        access = OpportunityAccessFactory(opportunity=pm_opportunity, user=mobile_user, accepted=True, suspended=False)
        client.force_login(program_manager_org_user_admin)
        response = client.post(
            self.url(program_manager_org.slug, pm_opportunity.opportunity_id, access.opportunity_access_id),
            data={"reason": "test"},
        )
        assert response.status_code == HTTPStatus.FOUND
        access.refresh_from_db()
        assert access.suspended is True

    def test_suspend_as_nm_org_admin_returns_404(
        self, client, organization, org_user_admin, mobile_user, pm_opportunity
    ):
        access = OpportunityAccessFactory(opportunity=pm_opportunity, user=mobile_user, accepted=True, suspended=False)
        client.force_login(org_user_admin)
        response = client.post(
            self.url(organization.slug, pm_opportunity.opportunity_id, access.opportunity_access_id),
            data={"reason": "test"},
        )
        assert response.status_code == HTTPStatus.NOT_FOUND
        access.refresh_from_db()
        assert access.suspended is False

    def test_suspend_as_nm_org_promoted_to_pm_returns_404(
        self, client, organization, org_user_admin, mobile_user, pm_opportunity
    ):
        # NM org later promoted to a global PM org — must still be blocked on another org's opp
        organization.program_manager = True
        organization.save()
        access = OpportunityAccessFactory(opportunity=pm_opportunity, user=mobile_user, accepted=True, suspended=False)
        client.force_login(org_user_admin)
        response = client.post(
            self.url(organization.slug, pm_opportunity.opportunity_id, access.opportunity_access_id),
            data={"reason": "test"},
        )
        assert response.status_code == HTTPStatus.NOT_FOUND
        access.refresh_from_db()
        assert access.suspended is False


@pytest.mark.django_db
class TestRevokeUserSuspension:
    def url(self, org_slug, opp_id, pk):
        return reverse("opportunity:revoke_user_suspension", args=(org_slug, opp_id, pk))

    def test_revoke_as_pm(
        self, client, mobile_user, program_manager_org, program_manager_org_user_admin, pm_opportunity
    ):
        access = OpportunityAccessFactory(opportunity=pm_opportunity, user=mobile_user, accepted=True, suspended=True)
        client.force_login(program_manager_org_user_admin)
        response = client.post(
            self.url(program_manager_org.slug, pm_opportunity.opportunity_id, access.opportunity_access_id),
            data={"next": "/"},
        )
        assert response.status_code == HTTPStatus.OK
        access.refresh_from_db()
        assert access.suspended is False

    def test_revoke_as_nm_org_admin_returns_404(
        self, client, organization, org_user_admin, mobile_user, pm_opportunity
    ):
        access = OpportunityAccessFactory(opportunity=pm_opportunity, user=mobile_user, accepted=True, suspended=True)
        client.force_login(org_user_admin)
        response = client.post(
            self.url(organization.slug, pm_opportunity.opportunity_id, access.opportunity_access_id),
            data={"next": "/"},
        )
        assert response.status_code == HTTPStatus.NOT_FOUND
        access.refresh_from_db()
        assert access.suspended is True

    def test_revoke_as_nm_org_promoted_to_pm_returns_404(
        self, client, organization, org_user_admin, mobile_user, pm_opportunity
    ):
        # NM org later promoted to a global PM org — must still be blocked on another org's opp
        organization.program_manager = True
        organization.save()
        access = OpportunityAccessFactory(opportunity=pm_opportunity, user=mobile_user, accepted=True, suspended=True)
        client.force_login(org_user_admin)
        response = client.post(
            self.url(organization.slug, pm_opportunity.opportunity_id, access.opportunity_access_id),
            data={"next": "/"},
        )
        assert response.status_code == HTTPStatus.NOT_FOUND
        access.refresh_from_db()
        assert access.suspended is True


@pytest.mark.django_db
def test_visit_export_count_boundary_dates(
    organization: Organization, org_user_member: User, opportunity: Opportunity, client: Client
):
    from_date = date.today() - timedelta(days=5)
    to_date = date.today() - timedelta(days=1)

    on_from_date = datetime.combine(from_date, time.min, tzinfo=UTC)
    on_to_date = datetime.combine(to_date, time.max, tzinfo=UTC)
    before_from_date = datetime.combine(from_date - timedelta(days=1), time.max, tzinfo=UTC)
    after_to_date = datetime.combine(to_date + timedelta(days=1), time.min, tzinfo=UTC)

    UserVisitFactory(opportunity=opportunity, visit_date=on_from_date)
    UserVisitFactory(opportunity=opportunity, visit_date=on_to_date)
    UserVisitFactory(opportunity=opportunity, visit_date=before_from_date)
    UserVisitFactory(opportunity=opportunity, visit_date=after_to_date)

    url = reverse("opportunity:visit_export_count", args=(organization.slug, opportunity.pk))
    client.force_login(org_user_member)
    response = client.get(
        url,
        data={
            "from_date": from_date.isoformat(),
            "to_date": to_date.isoformat(),
        },
    )

    assert response.status_code == HTTPStatus.OK
    assert "2 visits match your filters." in response.content.decode()


def _edit_url(opportunity):
    """The Edit page as the program's owner org, which is a program manager for it."""
    org_slug = opportunity.program.organization.slug
    return reverse("opportunity:edit", kwargs={"org_slug": org_slug, "opp_id": opportunity.opportunity_id})


@pytest.mark.django_db
@pytest.mark.parametrize(
    "url_name",
    [
        "opportunity:edit",
        "opportunity:add_payment_unit",
        "opportunity:add_payment_units",
        "opportunity:verification_flags_config",
    ],
)
def test_pm_only_pages_deny_the_delivering_org(client, org_user_admin, opportunity, url_name):
    """The opportunity menu only links these for program managers, so the delivering org can't open them by URL."""
    client.force_login(org_user_admin)
    response = client.get(reverse(url_name, args=(opportunity.organization.slug, opportunity.opportunity_id)))
    assert response.status_code == HTTPStatus.NOT_FOUND


@pytest.mark.django_db
class TestOpportunityEditActiveHistory:
    @pytest.fixture
    def program_admin(self, opportunity):
        return MembershipFactory.create(organization=opportunity.program.organization).user

    def test_edit_context_includes_active_events(self, client, program_admin, opportunity):
        client.force_login(program_admin)
        opportunity.active = False
        opportunity.save()

        url = _edit_url(opportunity)
        response = client.get(url)

        assert response.status_code == 200
        assert "active_events" in response.context
        assert len(response.context["active_events"]) == 1
        event_toggling_inactive = response.context["active_events"].filter(active=False).first()
        assert event_toggling_inactive is not None

    def test_edit_active_toggle_records_user_in_context(self, client, program_admin, opportunity):
        client.force_login(program_admin)

        url = _edit_url(opportunity)
        post_data = {
            "name": opportunity.name,
            "description": opportunity.description,
            "short_description": opportunity.short_description,
            "active": False,
            "currency": opportunity.currency_id,
            "country": opportunity.country_id,
            "delivery_type": opportunity.delivery_type_id,
            "is_test": opportunity.is_test,
            "users": "",
        }
        assert opportunity.active
        client.post(url, post_data)

        opportunity.refresh_from_db()
        assert not opportunity.active

        event_toggling_inactive = OpportunityActiveEvent.objects.filter(pgh_obj=opportunity, active=False).first()
        assert event_toggling_inactive is not None
        assert event_toggling_inactive.pgh_context is not None
        assert event_toggling_inactive.pgh_context.metadata["username"] == program_admin.username


@pytest.mark.django_db
@pytest.mark.parametrize("owner_is_member", [True, False])
def test_api_key_owner_warning(opportunity, owner_is_member):
    owner = opportunity.api_key.user
    if owner_is_member:
        make_membership(opportunity.program.organization, owner, "member")
    warning = api_key_owner_warning(opportunity)
    if owner_is_member:
        assert warning is None
    else:
        assert (owner.name or str(owner)) in warning
        assert opportunity.program.name in warning


@pytest.mark.django_db
def test_pinned_api_key_form(opportunity):
    assert pinned_api_key_form(opportunity).fixed_hq_server == opportunity.hq_server


def test_user_invite_redirects_for_ended_opportunity(client, org_user_member, organization):
    opportunity = OpportunityFactory(
        organization=organization,
        end_date=date.today() - timedelta(days=1),
    )
    client.force_login(org_user_member)
    url = reverse("opportunity:user_invite", args=[organization.slug, opportunity.opportunity_id])
    response = client.get(url)
    assert response.status_code == 302
    assert reverse("opportunity:detail", args=[organization.slug, opportunity.opportunity_id]) in response.url

    # POST should also redirect, not process the invite
    response = client.post(url, data={"users": "+15555555555"})
    assert response.status_code == 302
    assert reverse("opportunity:detail", args=[organization.slug, opportunity.opportunity_id]) in response.url


@pytest.mark.django_db
def test_resend_invites_redirects_for_opportunity_without_valid_end_date(
    client, org_user_member, organization, unusable_end_date
):
    opportunity = OpportunityFactory(organization=organization, end_date=unusable_end_date)
    PaymentUnitFactory(opportunity=opportunity)
    user = UserFactory(phone_number="+15555555555")
    invite = UserInviteFactory(
        opportunity=opportunity,
        phone_number=user.phone_number,
        status=UserInviteStatus.invited,
        opportunity_access=None,
    )
    client.force_login(org_user_member)
    url = reverse("opportunity:resend_user_invites", args=[organization.slug, opportunity.opportunity_id])
    with mock.patch("commcare_connect.opportunity.views.invite_user") as invite_user_task:
        response = client.post(url, data={"user_invite_ids": [invite.id]})
    assert response.status_code == 200
    assert (
        reverse("opportunity:detail", args=[organization.slug, opportunity.opportunity_id])
        in response.headers["HX-Redirect"]
    )
    invite_user_task.delay.assert_not_called()
    assert not OpportunityAccess.objects.filter(opportunity=opportunity).exists()


@pytest.mark.django_db
class TestAssignedTaskListView:
    def test_page_loads_with_no_tasks(
        self, organization: Organization, org_user_member: User, opportunity: Opportunity, client: Client
    ):
        client.force_login(org_user_member)
        url = reverse("opportunity:assigned_task_list", args=(organization.slug, opportunity.opportunity_id))
        response = client.get(url)
        assert response.status_code == 200
        assert response.context["total_tasks"] == 0
        assert response.context["open_tasks"] == 0
        assert response.context["complete_tasks"] == 0

    def test_page_shows_correct_metrics(
        self, organization: Organization, org_user_member: User, opportunity: Opportunity, client: Client
    ):
        access = OpportunityAccessFactory(opportunity=opportunity, accepted=True)
        AssignedTaskFactory(opportunity_access=access, status=AssignedTaskStatus.ASSIGNED)
        AssignedTaskFactory(opportunity_access=access, status=AssignedTaskStatus.ASSIGNED)
        AssignedTaskFactory(opportunity_access=access, status=AssignedTaskStatus.COMPLETED)

        client.force_login(org_user_member)
        url = reverse("opportunity:assigned_task_list", args=(organization.slug, opportunity.opportunity_id))
        response = client.get(url)
        assert response.status_code == 200
        assert response.context["total_tasks"] == 3
        assert response.context["open_tasks"] == 2
        assert response.context["complete_tasks"] == 1

    @pytest.fixture
    def two_tasks(self, opportunity):
        access = OpportunityAccessFactory(opportunity=opportunity, accepted=True)
        task = TaskTypeFactory(app=opportunity.deliver_app)
        at_assigned = AssignedTaskFactory(
            task_type=task, opportunity_access=access, status=AssignedTaskStatus.ASSIGNED
        )
        at_completed = AssignedTaskFactory(
            task_type=task, opportunity_access=access, status=AssignedTaskStatus.COMPLETED
        )
        return [at_assigned, at_completed]

    def test_filter_by_status_returns_filtered_table(
        self, two_tasks, organization, org_user_member, opportunity, client
    ):
        client.force_login(org_user_member)
        url = reverse("opportunity:assigned_task_list", args=(organization.slug, opportunity.opportunity_id))
        response = client.get(url, {"task_status": AssignedTaskStatus.ASSIGNED})
        assert response.status_code == 200

        # Returns filtered table with only assigned tasks
        assert len(response.context["table"].rows) == 1

        # Filters applied count in context is correct
        assert response.context["filters_applied_count"] == 1

        # Metric counts in context are unaffected by filters
        assert response.context["total_tasks"] == 2
        assert response.context["open_tasks"] == 1
        assert response.context["complete_tasks"] == 1

    def test_page_size_param_is_respected(self, organization, org_user_member, opportunity, client):
        access = OpportunityAccessFactory(opportunity=opportunity, accepted=True)
        for _ in range(30):
            AssignedTaskFactory(opportunity_access=access)

        client.force_login(org_user_member)
        url = reverse("opportunity:assigned_task_list", args=(organization.slug, opportunity.opportunity_id))
        response = client.get(url, {"page_size": 30})
        assert response.context["table"].page.paginator.per_page == 30


@pytest.mark.django_db
class TestTaskTypesConfig:
    MOCK_TASK_UNITS_PATH = "commcare_connect.opportunity.forms.assigned_tasks.get_task_units_for_app"

    @pytest.fixture
    def opp(self, pm_opportunity):
        return pm_opportunity

    @pytest.fixture
    def task_units(self):
        from commcare_connect.opportunity.app_xml import TaskUnit

        return [
            TaskUnit(id="task_1", name="Task One", description="Desc one"),
            TaskUnit(id="task_2", name="Task Two", description="Desc two"),
        ]

    def _url(self, opp):
        return reverse("opportunity:task_types_config", args=(opp.program.organization.slug, opp.opportunity_id))

    def test_unauthenticated_redirects(self, client, opportunity, task_units):
        url = self._url(opportunity)
        with mock.patch(self.MOCK_TASK_UNITS_PATH, return_value=task_units):
            response = client.get(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response["Location"] or "login" in response["Location"]

    def test_opp_non_pm_not_found(self, client, organization, org_user_admin, program_manager_org):
        program = ProgramFactory(organization=program_manager_org)
        pm_opp = OpportunityFactory(program=program, organization=organization)
        url = reverse("opportunity:task_types_config", args=(organization.slug, pm_opp.opportunity_id))
        client.force_login(org_user_admin)
        response = client.get(url)
        assert response.status_code == HTTPStatus.NOT_FOUND

    def test_opp_pm_success(
        self, client, organization, program_manager_org, program_manager_org_user_admin, task_units
    ):
        program = ProgramFactory(organization=program_manager_org)
        pm_opp = OpportunityFactory(program=program, organization=organization)
        url = reverse("opportunity:task_types_config", args=(program_manager_org.slug, pm_opp.opportunity_id))
        client.force_login(program_manager_org_user_admin)
        with mock.patch(self.MOCK_TASK_UNITS_PATH, return_value=task_units):
            response = client.get(url)
        assert response.status_code == HTTPStatus.OK

    def test_post_valid_data_creates_task_and_redirects(self, client, program_manager_org_user_admin, opp, task_units):
        client.force_login(program_manager_org_user_admin)
        with mock.patch(self.MOCK_TASK_UNITS_PATH, return_value=task_units):
            response = client.post(
                self._url(opp),
                data={
                    "task_unit_id": "task_1",
                    "name": "My Task",
                    "description": "A useful task description.",
                    "case_property": "",
                },
            )
        assert response.status_code == HTTPStatus.FOUND
        assert response["Location"] == self._url(opp)
        task_type = TaskType.objects.get(app=opp.deliver_app, name="My Task")
        assert task_type.slug == "task_1"

    def test_post_missing_data_rerenders_form_with_errors(
        self, client, program_manager_org_user_admin, opp, task_units
    ):
        client.force_login(program_manager_org_user_admin)
        with mock.patch(self.MOCK_TASK_UNITS_PATH, return_value=task_units):
            response = client.post(
                self._url(opp),
                data={
                    "name": "",
                    "description": "A useful task description.",
                    "task_unit_id": "",
                },
            )
        assert response.status_code == HTTPStatus.OK
        assert not TaskType.objects.filter(app=opp.deliver_app).exists()
        assert response.context["form"].errors

    # --- Edit task type tests ---

    @pytest.fixture
    def task_type(self, opp):
        return TaskTypeFactory(app=opp.deliver_app)

    def _edit_url(self, opp, task_type):
        return reverse(
            "opportunity:edit_task_type", args=(opp.program.organization.slug, opp.opportunity_id, task_type.pk)
        )

    def test_edit_task_type_get_returns_form(self, client, program_manager_org_user_admin, opp, task_type):
        client.force_login(program_manager_org_user_admin)
        response = client.get(self._edit_url(opp, task_type))
        assert response.status_code == HTTPStatus.OK
        assert response.context["form"].instance == task_type

    @pytest.mark.parametrize(
        "data, is_valid",
        [
            ({"name": "Updated Name", "description": "Updated Desc"}, True),
            ({"name": "", "description": "Desc"}, False),
        ],
    )
    def test_edit_task_type_post(self, client, program_manager_org_user_admin, opp, task_type, data, is_valid):
        client.force_login(program_manager_org_user_admin)
        response = client.post(self._edit_url(opp, task_type), data=data)
        assert response.status_code == HTTPStatus.OK
        if is_valid:
            assert response["HX-Redirect"] == self._url(opp)
            task_type.refresh_from_db()
            assert task_type.name == data["name"]
            assert task_type.description == data["description"]
        else:
            assert "HX-Redirect" not in response
            assert response.context["form"].errors

    def test_edit_task_type_requires_org_membership(self, client, user, opp, task_type):
        client.force_login(user)
        response = client.get(self._edit_url(opp, task_type))
        assert response.status_code == HTTPStatus.NOT_FOUND

    def test_edit_task_type_opp_requires_pm_role(self, client, organization, org_user_admin, program_manager_org):
        program = ProgramFactory(organization=program_manager_org)
        pm_opp = OpportunityFactory(program=program, organization=organization)
        task_type = TaskTypeFactory(app=pm_opp.deliver_app)
        url = reverse("opportunity:edit_task_type", args=(organization.slug, pm_opp.opportunity_id, task_type.pk))
        client.force_login(org_user_admin)
        response = client.get(url)
        assert response.status_code == HTTPStatus.NOT_FOUND

    def test_edit_task_type_scoped_to_opportunity_app(self, client, program_manager_org_user_admin, opp):
        other_task_type = TaskTypeFactory()  # different app
        client.force_login(program_manager_org_user_admin)
        response = client.get(self._edit_url(opp, other_task_type))
        assert response.status_code == HTTPStatus.NOT_FOUND


@pytest.mark.django_db
class TestTaskTable:
    def test_edit_button_renders_htmx_attributes(self, rf, opportunity, organization):
        task_type = TaskTypeFactory(app=opportunity.deliver_app)
        request = rf.get("/")
        table = TaskTable(
            TaskType.objects.filter(app=opportunity.deliver_app),
            org_slug=organization.slug,
            opp_id=opportunity.opportunity_id,
        )
        RequestConfig(request).configure(table)
        table.context = Context({"table": table})
        html = table.rows[0].get_cell("actions")
        expected_url = reverse(
            "opportunity:edit_task_type", args=(organization.slug, opportunity.opportunity_id, task_type.pk)
        )
        assert f'hx-get="{expected_url}"' in html
        assert 'hx-target="#edit-task-form"' in html


@pytest.mark.django_db
class TestWorkerTasksView:
    def _url(self, organization, opportunity):
        return reverse("opportunity:worker_tasks", args=(organization.slug, opportunity.opportunity_id))

    def test_unauthenticated_redirects(self, client, organization, opportunity):
        response = client.get(self._url(organization, opportunity))
        assert response.status_code == 302

    def test_empty_table(self, client, organization, opportunity, org_user_member):
        client.force_login(org_user_member)
        response = client.get(self._url(organization, opportunity))
        assert response.status_code == 200

    def test_with_data(self, client, organization, opportunity, org_user_member):
        client.force_login(org_user_member)

        access = OpportunityAccessFactory(opportunity=opportunity, accepted=True)
        UserInviteFactory(opportunity=opportunity, opportunity_access=access, status="accepted")
        AssignedTaskFactory(opportunity_access=access)
        AssignedTaskFactory(opportunity_access=access)

        url = self._url(organization, opportunity)

        response = client.get(url)
        assert response.status_code == 200

        # htmx tab load should return the table fragment
        response = client.get(url, HTTP_HX_REQUEST="true")
        assert response.status_code == 200
        assert b"Task Name" in response.content


@pytest.mark.django_db
class TestWorkerCompletedTaskTableView:
    def _url(self, organization, opportunity):
        return reverse("opportunity:user_tasks_table", args=(organization.slug, opportunity.opportunity_id))

    @override_switch(WORKER_VISITS_TASKS, active=True)
    def test_filters_tasks_by_user(self, client, organization, opportunity, org_user_member):
        client.force_login(org_user_member)
        access1 = OpportunityAccessFactory(opportunity=opportunity)
        access2 = OpportunityAccessFactory(opportunity=opportunity)
        task1 = AssignedTaskFactory(opportunity_access=access1)
        AssignedTaskFactory(opportunity_access=access2)

        response = client.get(self._url(organization, opportunity), {"user": access1.user.user_id})

        assert response.status_code == HTTPStatus.OK
        table = response.context["table"]
        assert list(table.data.data.values_list("pk", flat=True)) == [task1.pk]


@pytest.mark.django_db
class TestEditAssignedTask:
    @pytest.fixture
    def opp(self, program_manager_org):
        program = ProgramFactory(organization=program_manager_org)
        return OpportunityFactory(program=program, organization=program_manager_org)

    @pytest.fixture
    def assigned_task(self, opp, user):
        access = OpportunityAccessFactory(opportunity=opp, user=user)
        return AssignedTaskFactory(
            opportunity_access=access,
            task_type=TaskTypeFactory(app=opp.deliver_app),
            status=AssignedTaskStatus.ASSIGNED,
            due_date=date.today() + timedelta(days=7),
        )

    def _edit_url(self, opp, task):
        return reverse("opportunity:edit_assigned_task", args=(opp.organization.slug, opp.opportunity_id, task.pk))

    def test_list_page_renders_edit_button(self, client, program_manager_org_user_admin, opp, assigned_task):
        _create_social_app("ocs")
        client.force_login(program_manager_org_user_admin)
        url = reverse("opportunity:assigned_task_list", args=(opp.organization.slug, opp.opportunity_id))
        response = client.get(url)
        content = response.content.decode()
        edit_url = self._edit_url(opp, assigned_task)
        # Check button renders with correct hx-get
        assert f'hx-get="{edit_url}"' in content, f'Edit button hx-get not found. Looking for: hx-get="{edit_url}"'
        assert 'hx-target="#edit-assigned-task-form"' in content

    def test_get_returns_form(self, client, program_manager_org_user_admin, opp, assigned_task):
        client.force_login(program_manager_org_user_admin)
        response = client.get(self._edit_url(opp, assigned_task))
        assert response.status_code == HTTPStatus.OK
        assert "form" in response.context

    def test_post_valid_future_date(self, client, program_manager_org_user_admin, opp, assigned_task):
        client.force_login(program_manager_org_user_admin)
        future_date = date.today() + timedelta(days=14)
        response = client.post(
            self._edit_url(opp, assigned_task),
            data={"due_date": future_date.isoformat(), "reason": "Extended deadline"},
        )
        assert response.status_code == HTTPStatus.OK
        assert "HX-Redirect" in response
        assigned_task.refresh_from_db()
        assert assigned_task.due_date == future_date

    def test_post_past_date_rejected(self, client, program_manager_org_user_admin, opp, assigned_task):
        client.force_login(program_manager_org_user_admin)
        past_date = date.today() - timedelta(days=1)
        response = client.post(
            self._edit_url(opp, assigned_task),
            data={"due_date": past_date.isoformat()},
        )
        assert response.status_code == HTTPStatus.OK
        assert response.context["form"].errors

    def test_cannot_edit_completed_task(self, client, program_manager_org_user_admin, opp, user):
        access = OpportunityAccessFactory(opportunity=opp, user=user)
        completed_task = AssignedTaskFactory(
            opportunity_access=access,
            task_type=TaskTypeFactory(app=opp.deliver_app),
            status=AssignedTaskStatus.COMPLETED,
        )
        client.force_login(program_manager_org_user_admin)
        response = client.get(self._edit_url(opp, completed_task))
        assert response.status_code == HTTPStatus.NOT_FOUND

    def test_requires_org_membership(self, client, user, opp, assigned_task):
        client.force_login(user)
        response = client.get(self._edit_url(opp, assigned_task))
        assert response.status_code == HTTPStatus.NOT_FOUND

    def test_opp_allows_nm_and_pm_org_members(
        self, client, organization, org_user_admin, program_manager_org, program_manager_org_user_admin
    ):
        program = ProgramFactory(organization=program_manager_org)
        pm_opp = OpportunityFactory(program=program, organization=organization)
        access = OpportunityAccessFactory(opportunity=pm_opp)
        task = AssignedTaskFactory(
            opportunity_access=access,
            task_type=TaskTypeFactory(app=pm_opp.deliver_app),
            status=AssignedTaskStatus.ASSIGNED,
        )

        # NM org member (the opportunity's own org) can edit.
        nm_url = reverse(
            "opportunity:edit_assigned_task",
            args=(organization.slug, pm_opp.opportunity_id, task.pk),
        )
        client.force_login(org_user_admin)
        assert client.get(nm_url).status_code == HTTPStatus.OK

        # PM org member (the program's managing org) can also edit.
        pm_url = reverse(
            "opportunity:edit_assigned_task",
            args=(program_manager_org.slug, pm_opp.opportunity_id, task.pk),
        )
        client.force_login(program_manager_org_user_admin)
        assert client.get(pm_url).status_code == HTTPStatus.OK


@pytest.mark.django_db
class TestCreateTask:
    @pytest.fixture
    def opportunity(self, pm_opportunity):
        return pm_opportunity

    @pytest.fixture
    def access(self, opportunity):
        return OpportunityAccessFactory(opportunity=opportunity, accepted=True, suspended=False)

    def _url(self, opportunity, org=None):
        org = org or opportunity.program.organization
        return reverse("opportunity:create_task", args=(org.slug, opportunity.opportunity_id))

    def test_create_task_success(self, client, program_manager_org_user_admin, opportunity, access):
        client.force_login(program_manager_org_user_admin)
        task = TaskTypeFactory(app=opportunity.deliver_app, case_property="some_prop")
        due_date = date.today() + timedelta(days=7)

        with mock.patch("commcare_connect.commcarehq.api.bulk_update_usercases") as mock_update:
            response = client.post(
                self._url(opportunity),
                data={"task": task.pk, "access": access.pk, "due_date": due_date.isoformat()},
            )

        assert response.status_code == HTTPStatus.OK
        assert "HX-Redirect" in response
        assigned = AssignedTask.objects.get(task_type=task, opportunity_access=access)
        assert assigned.due_date == due_date
        assert assigned.status == AssignedTaskStatus.ASSIGNED
        assert assigned.assigned_by == program_manager_org_user_admin
        mock_update.assert_called_once_with({access: {"properties": {"some_prop": "1"}}})
        msgs = list(get_messages(response.wsgi_request))
        assert any("successfully" in str(m) for m in msgs)

    def test_create_task_already_assigned_shows_error(
        self, client, program_manager_org_user_admin, opportunity, access
    ):
        client.force_login(program_manager_org_user_admin)
        task = TaskTypeFactory(app=opportunity.deliver_app)
        due_date = date.today() + timedelta(days=7)

        with mock.patch.object(AssignedTask, "assign", side_effect=TaskAlreadyAssignedError):
            response = client.post(
                self._url(opportunity),
                data={"task": task.pk, "access": access.pk, "due_date": due_date.isoformat()},
            )

        assert response.status_code == HTTPStatus.OK
        msgs = list(get_messages(response.wsgi_request))
        assert any("already assigned" in str(m) for m in msgs)

    def test_create_task_hq_failure_shows_error_and_no_row(
        self, client, program_manager_org_user_admin, opportunity, access
    ):
        client.force_login(program_manager_org_user_admin)
        task = TaskTypeFactory(app=opportunity.deliver_app, case_property="some_prop")
        due_date = date.today() + timedelta(days=7)

        with mock.patch(
            "commcare_connect.commcarehq.api.bulk_update_usercases",
            side_effect=CommCareHQAPIException("boom"),
        ):
            response = client.post(
                self._url(opportunity),
                data={"task": task.pk, "access": access.pk, "due_date": due_date.isoformat()},
            )

        assert response.status_code == HTTPStatus.OK
        assert "HX-Redirect" in response
        assert not AssignedTask.objects.filter(task_type=task, opportunity_access=access).exists()
        msgs = list(get_messages(response.wsgi_request))
        assert any("CommCare HQ" in str(m) for m in msgs)

    def test_create_task_ocs_failure_shows_error(self, client, program_manager_org_user_admin, opportunity, access):
        client.force_login(program_manager_org_user_admin)
        task = TaskTypeFactory(app=opportunity.deliver_app)
        due_date = date.today() + timedelta(days=7)

        with mock.patch.object(AssignedTask, "assign", side_effect=OcsApiError("boom")):
            response = client.post(
                self._url(opportunity),
                data={"task": task.pk, "access": access.pk, "due_date": due_date.isoformat()},
            )

        assert response.status_code == HTTPStatus.OK
        msgs = list(get_messages(response.wsgi_request))
        assert any("chatbot" in str(m).lower() for m in msgs)

    def test_create_task_invalid_form(self, client, program_manager_org_user_admin, opportunity):
        _create_social_app("ocs")
        client.force_login(program_manager_org_user_admin)
        response = client.post(self._url(opportunity), data={})
        assert response.status_code == HTTPStatus.OK
        assert response.context["form"].errors
        assert AssignedTask.objects.count() == 0

    def test_create_task_schedules_push_notification(
        self, client, program_manager_org_user_admin, opportunity, access, django_capture_on_commit_callbacks
    ):
        client.force_login(program_manager_org_user_admin)
        task = TaskTypeFactory(app=opportunity.deliver_app)
        due_date = date.today() + timedelta(days=7)

        with (
            mock.patch("commcare_connect.opportunity.tasks.send_task_assignment_notification.delay") as delay_patch,
            django_capture_on_commit_callbacks(execute=True),
        ):
            response = client.post(
                self._url(opportunity),
                data={"task": task.pk, "access": access.pk, "due_date": due_date.isoformat()},
            )

        assert response.status_code == HTTPStatus.OK
        assigned = AssignedTask.objects.get(task_type=task, opportunity_access=access)
        delay_patch.assert_called_once_with(assigned.pk)

    @pytest.mark.parametrize(
        "user_fixture, opportunity_fixture",
        [
            ("user", "opportunity"),
            ("org_user_admin", "pm_opportunity"),
        ],
        ids=["no_org_membership", "no_pm_role"],
    )
    def test_permission_denied(self, client, request, user_fixture, opportunity_fixture):
        user = request.getfixturevalue(user_fixture)
        opp = request.getfixturevalue(opportunity_fixture)
        client.force_login(user)
        # Mounted on the delivery org, so the no_pm_role case is denied as the NM it is.
        response = client.post(self._url(opp, org=opp.organization), data={})
        assert response.status_code == HTTPStatus.NOT_FOUND


@pytest.mark.django_db
class TestDeleteTasks:
    @pytest.fixture
    def opportunity(self, pm_opportunity):
        return pm_opportunity

    @pytest.fixture
    def assigned_tasks(self, opportunity):
        access = OpportunityAccessFactory(opportunity=opportunity)
        return AssignedTaskFactory.create_batch(3, opportunity_access=access, status=AssignedTaskStatus.ASSIGNED)

    def _url(self, opportunity, org=None):
        org = org or opportunity.program.organization
        return reverse("opportunity:delete_tasks", args=(org.slug, opportunity.opportunity_id))

    def test_delete_tasks_success(self, client, program_manager_org_user_admin, opportunity, assigned_tasks):
        client.force_login(program_manager_org_user_admin)
        task_ids = [t.pk for t in assigned_tasks[:2]]
        response = client.post(self._url(opportunity), data={"task_ids": task_ids})
        assert response.status_code == HTTPStatus.OK
        assert "HX-Redirect" in response
        assert AssignedTask.objects.filter(pk__in=task_ids).count() == 0
        assert AssignedTask.objects.filter(pk=assigned_tasks[2].pk).exists()
        msgs = list(get_messages(response.wsgi_request))
        assert any("2 task(s)" in str(m) for m in msgs)

    def test_cannot_delete_completed_tasks(self, client, program_manager_org_user_admin, opportunity):
        access = OpportunityAccessFactory(opportunity=opportunity)
        completed = AssignedTaskFactory(
            opportunity_access=access,
            task_type=TaskTypeFactory(app=opportunity.deliver_app),
            status=AssignedTaskStatus.COMPLETED,
        )
        assigned = AssignedTaskFactory(
            opportunity_access=access,
            task_type=TaskTypeFactory(app=opportunity.deliver_app),
            status=AssignedTaskStatus.ASSIGNED,
        )
        client.force_login(program_manager_org_user_admin)
        response = client.post(self._url(opportunity), data={"task_ids": [completed.pk, assigned.pk]})
        assert response.status_code == HTTPStatus.OK
        assert AssignedTask.objects.filter(pk=completed.pk).exists()
        assert not AssignedTask.objects.filter(pk=assigned.pk).exists()

    @pytest.mark.parametrize(
        "data",
        [
            {},
            {"task_ids": ["abc"]},
            {"task_ids": ["1", "xyz"]},
        ],
        ids=["empty", "non_integer", "mixed"],
    )
    def test_invalid_task_ids(self, client, program_manager_org_user_admin, opportunity, data):
        client.force_login(program_manager_org_user_admin)
        response = client.post(self._url(opportunity), data=data)
        assert response.status_code == HTTPStatus.BAD_REQUEST

    def test_only_deletes_tasks_for_opportunity(
        self,
        client,
        program_manager_org_user_admin,
        opportunity,
    ):
        other_opp = OpportunityFactory(organization=opportunity.organization)
        other_access = OpportunityAccessFactory(opportunity=other_opp)
        other_task = AssignedTaskFactory(
            opportunity_access=other_access,
            task_type=TaskTypeFactory(app=other_opp.deliver_app),
        )
        client.force_login(program_manager_org_user_admin)
        response = client.post(self._url(opportunity), data={"task_ids": [other_task.pk]})
        assert response.status_code == HTTPStatus.OK
        assert AssignedTask.objects.filter(pk=other_task.pk).exists()

    @pytest.mark.parametrize(
        "user_fixture, opportunity_fixture",
        [
            ("user", "opportunity"),
            ("org_user_admin", "pm_opportunity"),
        ],
        ids=["no_org_membership", "no_pm_role"],
    )
    def test_permission_denied(self, client, request, user_fixture, opportunity_fixture):
        user = request.getfixturevalue(user_fixture)
        opp = request.getfixturevalue(opportunity_fixture)
        client.force_login(user)
        # Mounted on the delivery org, so the no_pm_role case is denied as the NM it is.
        response = client.post(self._url(opp, org=opp.organization), data={"task_ids": [1]})
        assert response.status_code == HTTPStatus.NOT_FOUND

    def test_delete_tasks_resets_hq_case_property(self, client, program_manager_org_user_admin, opportunity):
        access = OpportunityAccessFactory(opportunity=opportunity)
        task_type = TaskTypeFactory(app=opportunity.deliver_app, case_property="needs_assessment")
        task = AssignedTaskFactory(
            opportunity_access=access,
            task_type=task_type,
            status=AssignedTaskStatus.ASSIGNED,
        )
        client.force_login(program_manager_org_user_admin)

        with mock.patch("commcare_connect.commcarehq.api.bulk_update_usercases") as mock_update:
            response = client.post(self._url(opportunity), data={"task_ids": [task.pk]})

        assert response.status_code == HTTPStatus.OK
        assert not AssignedTask.objects.filter(pk=task.pk).exists()
        mock_update.assert_called_once_with({access: {"properties": {"needs_assessment": ""}}})

    def test_delete_tasks_hq_failure_shows_error_and_keeps_tasks(
        self, client, program_manager_org_user_admin, opportunity
    ):
        access = OpportunityAccessFactory(opportunity=opportunity)
        task_type = TaskTypeFactory(app=opportunity.deliver_app, case_property="needs_assessment")
        task = AssignedTaskFactory(
            opportunity_access=access,
            task_type=task_type,
            status=AssignedTaskStatus.ASSIGNED,
        )
        client.force_login(program_manager_org_user_admin)

        with mock.patch(
            "commcare_connect.commcarehq.api.bulk_update_usercases",
            side_effect=CommCareHQAPIException("boom"),
        ):
            response = client.post(self._url(opportunity), data={"task_ids": [task.pk]})

        assert response.status_code == HTTPStatus.OK
        assert "HX-Redirect" in response
        assert AssignedTask.objects.filter(pk=task.pk).exists()
        msgs = list(get_messages(response.wsgi_request))
        assert any("could not update CommCare HQ" in str(m) for m in msgs)


@pytest.mark.django_db
def test_fetch_audio_attachment_returns_file(client, organization, opportunity):
    viewer = MembershipFactory(organization=organization, role="viewer").user
    visit = UserVisitFactory.create(opportunity=opportunity)
    audio = AudioAttachmentFactory.create(user_visit=visit, content_type="audio/mp4")
    storages["default"].save(str(audio.blob_id), ContentFile(b"audiobytes"))

    url = reverse(
        "opportunity:fetch_audio_attachment",
        args=(organization.slug, opportunity.id, audio.pk),
    )
    client.force_login(viewer)
    response = client.get(url)

    assert response.status_code == 200
    assert response["Content-Type"] == "audio/mp4"
    assert b"".join(response.streaming_content) == b"audiobytes"


@pytest.mark.django_db
def test_fetch_audio_attachment_wrong_opportunity_returns_404(client, organization, org_user_member, opportunity):
    other_visit = UserVisitFactory.create()  # belongs to a different opportunity
    audio = AudioAttachmentFactory.create(user_visit=other_visit)
    storages["default"].save(str(audio.blob_id), ContentFile(b"audiobytes"))

    url = reverse(
        "opportunity:fetch_audio_attachment",
        args=(organization.slug, opportunity.id, audio.pk),
    )
    client.force_login(org_user_member)
    response = client.get(url)

    assert response.status_code == 404


@pytest.mark.django_db
def test_user_visit_details_renders_audio_player(client, organization, org_user_member, opportunity):
    form_json = {
        "domain": "test",
        "id": "xform-123",
        "app_id": "app-1",
        "build_id": "build-1",
        "received_on": "2026-06-30T00:00:00Z",
        "form": {"@xmlns": "http://example.com/form"},
        "metadata": {
            "timeStart": "2026-06-30T00:00:00Z",
            "timeEnd": "2026-06-30T00:05:00Z",
            "app_build_version": "1",
            "username": "worker",
            "location": None,
        },
        "attachments": {},
    }
    visit = UserVisitFactory.create(opportunity=opportunity, form_json=form_json)
    audio = AudioAttachmentFactory.create(user_visit=visit, transcript="hello world")

    url = reverse(
        "opportunity:user_visit_details",
        args=(organization.slug, opportunity.opportunity_id, visit.user_visit_id),
    )
    client.force_login(org_user_member)
    response = client.get(url)

    assert response.status_code == 200
    audio_url = reverse(
        "opportunity:fetch_audio_attachment",
        args=(organization.slug, opportunity.opportunity_id, audio.pk),
    )
    assert audio_url.encode() in response.content
    assert b"hello world" in response.content


@pytest.mark.django_db
class TestAudioAttachmentTranscribe:
    def _url(self, organization, opportunity, audio):
        return reverse(
            "opportunity:audio_attachment_transcribe",
            args=(organization.slug, opportunity.opportunity_id, audio.pk),
        )

    def test_get_renders_form(self, client, organization, org_user_member, opportunity):
        worker = UserFactory(name="Gabriella Nelson")
        visit = UserVisitFactory.create(opportunity=opportunity, user=worker)
        audio = AudioAttachmentFactory.create(user_visit=visit)

        client.force_login(org_user_member)
        response = client.get(self._url(organization, opportunity, audio))

        assert response.status_code == 200
        assert opportunity.program.name.encode() in response.content
        assert b"Connect Workers" in response.content
        assert b"Gabriella Nelson" in response.content

    def test_post_saves_transcript_and_translation(self, client, organization, org_user_member, opportunity):
        visit = UserVisitFactory.create(opportunity=opportunity)
        audio = AudioAttachmentFactory.create(user_visit=visit)

        client.force_login(org_user_member)
        response = client.post(
            self._url(organization, opportunity, audio),
            data={"transcript": "hello", "translation": "bonjour"},
        )

        audio.refresh_from_db()
        assert audio.transcript == "hello"
        assert audio.translation == "bonjour"
        assert response.status_code == 302
        assert response.url == (
            f"{reverse('opportunity:user_visits_list', args=(organization.slug, opportunity.opportunity_id))}"
            f"?{urlencode({'user': visit.user.user_id})}"
        )

    def test_program_manager_cannot_access(
        self, client, organization, program_manager_org, program_manager_org_user_admin
    ):
        program = ProgramFactory(organization=program_manager_org)
        pm_opp = OpportunityFactory(program=program, organization=organization)
        visit = UserVisitFactory.create(opportunity=pm_opp)
        audio = AudioAttachmentFactory.create(user_visit=visit)

        client.force_login(program_manager_org_user_admin)
        response = client.get(self._url(program_manager_org, pm_opp, audio))

        assert response.status_code == 404

    def test_wrong_opportunity_returns_404(self, client, organization, org_user_member, opportunity):
        other_visit = UserVisitFactory.create()  # belongs to a different opportunity
        audio = AudioAttachmentFactory.create(user_visit=other_visit)

        client.force_login(org_user_member)
        response = client.get(self._url(organization, opportunity, audio))

        assert response.status_code == 404


@pytest.mark.django_db
class TestUserVisitsListVisitIdParam:
    def _make_visits(self, opportunity, mobile_user):
        access = mobile_user.opportunityaccess_set.first()
        return [
            UserVisitFactory(
                opportunity=opportunity,
                user=mobile_user,
                opportunity_access=access,
                visit_date=datetime(2024, 1, 1, tzinfo=UTC) + timedelta(days=i),
            )
            for i in range(25)
        ]

    @pytest.mark.parametrize(
        "extra_query, expected_page",
        [
            # The 21st visit in date order is on page 2 at the default page size of 20.
            ("", 2),
            # An explicit page param is not overridden.
            ("&page=1", 1),
        ],
        ids=["jumps_to_containing_page", "explicit_page_not_overridden"],
    )
    def test_visit_id_param(
        self, client, organization, org_user_member, opportunity, mobile_user, extra_query, expected_page
    ):
        visits = self._make_visits(opportunity, mobile_user)
        target = visits[20]

        client.force_login(org_user_member)
        url = reverse(
            "opportunity:user_visit_verification_table", args=(organization.slug, opportunity.opportunity_id)
        )
        response = client.get(f"{url}?user={mobile_user.user_id}&visit_id={target.user_visit_id}{extra_query}")

        assert response.status_code == HTTPStatus.OK
        table = response.context["table"]
        assert table.page.number == expected_page
        assert any(row.record.pk == target.pk for row in table.page.object_list) == (expected_page == 2)


@pytest.mark.django_db
class TestOpportunityDeliveryStatsTiles:
    def _url(self, organization, opportunity):
        return reverse("opportunity:delivery_stats", args=(organization.slug, opportunity.opportunity_id))

    def test_tiles_hidden_by_default(self, client, organization, org_user_member, opportunity):
        client.force_login(org_user_member)
        response = client.get(self._url(organization, opportunity))

        assert response.status_code == 200
        assert b"View Progress Map" not in response.content
        assert b"Audit Opportunity" not in response.content
        assert b"Tasks Assigned to Connect Workers" not in response.content

    @pytest.mark.parametrize(
        "flag_name, tile_text",
        [(MICROPLANNING, b"View Progress Map"), (WEEKLY_PERFORMANCE_REPORT, b"Audit Opportunity")],
        ids=["progress_map", "audit"],
    )
    @pytest.mark.parametrize("scope", ["opportunity", "program", "organization"])
    def test_tile_shown_when_flag_enabled(
        self, client, organization, org_user_member, opportunity, scope, flag_name, tile_text
    ):
        flag = Flag.objects.create(name=flag_name)
        if scope == "opportunity":
            flag.opportunities.add(opportunity)
        elif scope == "program":
            program = ProgramFactory(organization=organization)
            opportunity.program = program
            opportunity.save(update_fields=["program"])
            flag.programs.add(program)
        elif scope == "organization":
            flag.organizations.add(organization)

        client.force_login(org_user_member)
        response = client.get(self._url(organization, opportunity))

        assert tile_text in response.content

    def test_tasks_tile_shown_only_with_switch_and_configured_task_type(
        self, client, organization, org_user_member, opportunity
    ):
        client.force_login(org_user_member)

        with override_switch(WORKER_VISITS_TASKS, active=True):
            response = client.get(self._url(organization, opportunity))
        assert b"Tasks Assigned to Connect Workers" not in response.content

        TaskTypeFactory(opportunity=opportunity, is_active=True)
        with override_switch(WORKER_VISITS_TASKS, active=True):
            response = client.get(self._url(organization, opportunity))
        assert b"Tasks Assigned to Connect Workers" in response.content


@mock.patch("commcare_connect.opportunity.views.bulk_update_payments_task.delay")
def test_payment_import_redirects_with_payment_task_id(mock_delay, client, organization, opportunity, org_user_member):
    mock_delay.return_value.id = "task-123"
    client.force_login(org_user_member)
    url = reverse("opportunity:payment_import", args=(organization.slug, opportunity.id))
    csv_bytes = b"username,payment amount,payment date (yyyy-mm-dd),payment method,payment operator\n"
    upload = SimpleUploadedFile("payments.csv", csv_bytes, content_type="text/csv")

    response = client.post(url, {"payments": upload})

    assert response.status_code == 302
    assert "payment_import_task_id=task-123" in response.url
    assert "export_task_id=" not in response.url


@pytest.mark.parametrize(
    ("filename", "content_type"),
    [
        ("payments.pdf", "application/pdf"),
        ("payments.txt", "text/plain"),
        ("payments", "application/octet-stream"),
        ("payments", ""),
        (None, None),  # No file was selected at all.
    ],
)
@mock.patch("commcare_connect.opportunity.views.bulk_update_payments_task.delay")
def test_payment_import_rejects_unsupported_formats(
    mock_delay, filename, content_type, client, organization, opportunity, org_user_member
):
    client.force_login(org_user_member)
    url = reverse("opportunity:payment_import", args=(organization.slug, opportunity.id))
    data = {}
    if filename:
        data["payments"] = SimpleUploadedFile(filename, b"not a spreadsheet", content_type=content_type)

    response = client.post(url, data, follow=True)

    assert response.status_code == 200
    mock_delay.assert_not_called()
    message = str(list(response.context["messages"])[0])
    assert message == "File format not supported. Please upload a CSV, XLSX file."


# A watcher org's ceiling is VIEW, which is below the STANDARD the export floor asks for.
@pytest.mark.parametrize("relationship,allowed", [("delivery", True), ("watcher", False), ("unrelated", False)])
@mock.patch("commcare_connect.utils.celery.AsyncResult")
def test_payment_import_status_in_progress(
    mock_async_result, relationship, allowed, client, organization, opportunity, org_user_member
):
    """The URL carries a task id, so the acting org is checked against the task's own opportunity."""
    task = mock_async_result.return_value
    task._get_task_meta.return_value = {"status": "PROGRESS", "args": [opportunity.id]}
    task.info = {"message": "Payment Record Import is in progress."}

    acting_org, user = organization, org_user_member
    if relationship != "delivery":
        acting_org = OrganizationFactory()
        user = MembershipFactory(organization=acting_org, role=UserOrganizationMembership.Role.MEMBER).user
        if relationship == "watcher":
            opportunity.program.watchers.add(acting_org)

    client.force_login(user)
    url = reverse("opportunity:payment_import_status", args=(acting_org.slug, "task-xyz"))

    response = client.get(url)

    if not allowed:
        assert response.status_code == 404, f"{relationship} org reached another org's import"
        return
    content = response.content.decode()
    assert response.status_code == 200
    assert "Payment Record Import is in progress." in content
    assert "hx-get" in content  # keeps polling while not complete
    # A task that never resolves would otherwise leave the backdrop blocking the page for good.
    assert "Close" in content


@mock.patch("commcare_connect.utils.celery.AsyncResult")
def test_payment_import_status_complete_without_errors_refreshes_page(
    mock_async_result, client, organization, opportunity, org_user_member
):
    """Nothing to show in the modal, so the page reloads and reports the outcome as a banner."""
    task = mock_async_result.return_value
    task._get_task_meta.return_value = {
        "status": "SUCCESS",
        "args": [opportunity.id],
        "result": {"message": "done", "is_error": False, "errors": {}},
    }
    task.info = {"message": "done"}
    client.force_login(org_user_member)
    url = reverse("opportunity:payment_import_status", args=(organization.slug, "task-xyz"))

    response = client.get(url)

    assert response["HX-Refresh"] == "true"
    assert response.content == b""


@mock.patch("commcare_connect.utils.celery.AsyncResult")
def test_payment_import_status_complete_with_errors_shows_modal(
    mock_async_result, client, organization, opportunity, org_user_member
):
    errors = {"Username is required": [3, 5], "Payment amount must be a number": [2]}
    task = mock_async_result.return_value
    task._get_task_meta.return_value = {
        "status": "SUCCESS",
        "args": [opportunity.id],
        "result": {"message": "3 rows have errors", "is_error": True, "errors": errors},
    }
    task.info = {"message": "3 rows have errors"}
    client.force_login(org_user_member)
    url = reverse("opportunity:payment_import_status", args=(organization.slug, "task-xyz"))

    response = client.get(url)

    content = response.content.decode()
    assert "HX-Refresh" not in response
    assert "Username is required" in content
    assert "3, 5" in content
    assert "Error Description" in content
    assert "hx-get" not in content  # polling stops once complete


@pytest.mark.parametrize(
    ("is_error", "expected", "unexpected"),
    [(False, "All done! View status.", "Failed."), (True, "Failed. View details.", "All done!")],
)
@mock.patch("commcare_connect.utils.celery.AsyncResult")
def test_export_status_marks_failed_import(
    mock_async_result, is_error, expected, unexpected, client, organization, opportunity, org_user_member
):
    """The visit import catches its own failures and still finishes, so the task alone does not say it failed."""
    message = (
        "Visit status import failed: bad file"
        if is_error
        else "Visit status import complete.<br>2 visits approved, 0 visits rejected."
    )
    task = mock_async_result.return_value
    task._get_task_meta.return_value = {
        "status": "SUCCESS",
        "args": [opportunity.id],
        "result": {"message": message, "is_error": is_error, "errors": {}},
    }
    task.info = {"message": message}
    client.force_login(org_user_member)
    url = reverse("opportunity:export_status", args=(organization.slug, "task-xyz"))

    response = client.get(url)

    content = response.content.decode()
    assert response.status_code == 200
    assert expected in content
    assert unexpected not in content
    assert message in content


@pytest.mark.parametrize(
    ("is_error", "expected_class"),
    [(False, "bg-message-success"), (True, "bg-message-error")],
)
@pytest.mark.parametrize("is_watcher", [False, True])
@mock.patch("commcare_connect.opportunity.views.worker.AsyncResult")
def test_worker_payments_shows_import_banner_on_reload(
    mock_async_result, is_watcher, is_error, expected_class, client, organization, opportunity, org_user_member
):
    message = "Payment status uploaded successfully for 3 users." if not is_error else "No payments were uploaded."
    task = mock_async_result.return_value
    task.args = [opportunity.id]
    task.status = "SUCCESS"
    task.result = {"message": message, "is_error": is_error}
    task.info = {"message": message}
    acting_org, user = organization, org_user_member
    if is_watcher:
        # A watcher can view the payments page but not the import, which needs standard access.
        acting_org = OrganizationFactory()
        user = MembershipFactory(organization=acting_org, role=UserOrganizationMembership.Role.MEMBER).user
        opportunity.program.watchers.add(acting_org)
    client.force_login(user)
    url = reverse("opportunity:worker_payments", args=(acting_org.slug, opportunity.id))

    response = client.get(url, {"payment_import_task_id": "task-xyz"})

    content = response.content.decode()
    assert response.status_code == 200
    if is_watcher:
        assert message not in content
        assert response.context["payment_import_task_id"] is None
        return
    assert message in content
    assert expected_class in content  # success -> green banner, error -> red banner


@mock.patch("commcare_connect.opportunity.views.worker.AsyncResult")
def test_worker_payments_opens_modal_for_import_errors(
    mock_async_result, client, organization, opportunity, org_user_member
):
    task = mock_async_result.return_value
    task.args = [opportunity.id]
    task.status = "SUCCESS"
    task.result = {
        "message": "3 rows have errors",
        "is_error": True,
        "errors": {"Username is required": [3, 5], "Payment amount must be a number": [2]},
    }
    task.info = {"message": "3 rows have errors"}
    client.force_login(org_user_member)
    url = reverse("opportunity:worker_payments", args=(organization.slug, opportunity.id))

    response = client.get(url, {"payment_import_task_id": "task-xyz"})

    content = response.content.decode()
    assert response.status_code == 200
    # The task id is kept so the modal endpoint is called; the errors themselves render there.
    assert response.context["payment_import_task_id"] == "task-xyz"
    assert "payment-import-modal-container" in content
    # The summary is not also shown as a banner.
    assert "bg-message-error" not in content


@mock.patch("commcare_connect.opportunity.views.worker.AsyncResult")
def test_worker_payments_stops_polling_once_import_succeeds(
    mock_async_result, client, organization, opportunity, org_user_member
):
    """Without this the modal endpoint would ask for a refresh on every load, looping forever."""
    task = mock_async_result.return_value
    task.args = [opportunity.id]
    task.status = "SUCCESS"
    task.result = {"message": "Payment status uploaded successfully for 3 users.", "is_error": False, "errors": {}}
    task.info = {"message": "Payment status uploaded successfully for 3 users."}
    client.force_login(org_user_member)
    url = reverse("opportunity:worker_payments", args=(organization.slug, opportunity.id))

    response = client.get(url, {"payment_import_task_id": "task-xyz"})

    assert response.context["payment_import_task_id"] is None
    assert "payment_import_status" not in response.content.decode()


@pytest.mark.parametrize("is_error", [False, True])
@mock.patch("commcare_connect.opportunity.views.worker.AsyncResult")
def test_worker_payments_shows_import_banner_only_once(
    mock_async_result, is_error, client, organization, opportunity, org_user_member
):
    """A refresh or a back navigation must not report the same import again."""
    message = "No payments were uploaded." if is_error else "Payment status uploaded successfully for 3 users."
    task = mock_async_result.return_value
    task.args = [opportunity.id]
    task.status = "SUCCESS"
    task.result = {"message": message, "is_error": is_error, "errors": {}}
    task.info = {"message": message}
    client.force_login(org_user_member)
    url = reverse("opportunity:worker_payments", args=(organization.slug, opportunity.id))

    first = client.get(url, {"payment_import_task_id": "task-xyz"})
    assert message in first.content.decode()

    # The task id is still in the URL, but its outcome has been shown and is not shown again.
    repeat = client.get(url, {"payment_import_task_id": "task-xyz"})

    assert repeat.status_code == 200
    assert message not in repeat.content.decode()


@mock.patch("commcare_connect.opportunity.views.worker.AsyncResult")
@mock.patch("commcare_connect.utils.celery.AsyncResult")
def test_worker_payments_shows_import_error_modal_only_once(
    mock_status_async_result, mock_view_async_result, client, organization, opportunity, org_user_member
):
    """The errors are delivered by the modal endpoint, so a later page load must not reopen it."""
    result = {
        "message": "3 rows have errors",
        "is_error": True,
        "errors": {"Username is required": [3, 5]},
    }
    status_task = mock_status_async_result.return_value
    status_task._get_task_meta.return_value = {"status": "SUCCESS", "args": [opportunity.id], "result": result}
    status_task.info = {"message": result["message"]}
    view_task = mock_view_async_result.return_value
    view_task.args = [opportunity.id]
    view_task.status = "SUCCESS"
    view_task.result = result
    view_task.info = {"message": result["message"]}
    client.force_login(org_user_member)
    url = reverse("opportunity:worker_payments", args=(organization.slug, opportunity.id))
    status_url = reverse("opportunity:payment_import_status", args=(organization.slug, "task-xyz"))

    modal = client.get(status_url)
    assert "Username is required" in modal.content.decode()

    repeat = client.get(url, {"payment_import_task_id": "task-xyz"})

    assert repeat.status_code == 200
    # Nothing opens the modal endpoint again.
    assert repeat.context["payment_import_task_id"] is None
    assert "payment_import_status" not in repeat.content.decode()


@mock.patch("commcare_connect.opportunity.views.worker.AsyncResult")
def test_worker_payments_reports_a_crashed_import_task(
    mock_async_result, client, organization, opportunity, org_user_member
):
    """A task that died carries the exception in `result`, not the progress meta dict."""
    task = mock_async_result.return_value
    task.args = [opportunity.id]
    task.status = "FAILURE"
    task.result = ValueError("worker died")
    task.info = ValueError("worker died")
    client.force_login(org_user_member)
    url = reverse("opportunity:worker_payments", args=(organization.slug, opportunity.id))

    response = client.get(url, {"payment_import_task_id": "task-xyz"})

    content = response.content.decode()
    assert response.status_code == 200
    assert "The payment import failed. Please try again." in content
    # Nothing left to poll for, so the modal is not opened again.
    assert response.context["payment_import_task_id"] is None


@pytest.mark.parametrize(
    "access_level, expected",
    [
        (AccessLevel.NONE, None),
        (AccessLevel.VIEW, None),
        (AccessLevel.STANDARD, "task-123"),
        (AccessLevel.ADMIN, "task-123"),
    ],
)
def test_get_export_task_id_requires_standard_access(rf, opportunity, access_level, expected):
    request = rf.get("/", {"export_task_id": "task-123"})
    with mock.patch(
        "commcare_connect.opportunity.views.opportunity_access_level_from_request", return_value=access_level
    ):
        assert get_export_task_id(request, opportunity) == expected


@pytest.mark.django_db
@pytest.mark.parametrize("valid", [True, False])
def test_add_api_key_only_signals_a_reload_when_the_key_was_saved(rf, organization, valid):
    """A rejected key must not close the modal or reload the key select, which would empty it."""
    user = UserFactory()
    data = {"hq_server": HQServerFactory().id, "api_key": "a-new-api-key-value" if valid else ""}
    request = rf.post("/", data)
    request.user = user
    response = add_api_key(request, organization.slug)
    assert (response.headers.get("HX-Trigger") == "reload_api_keys") is valid
    assert HQApiKey.objects.filter(user=user).exists() is valid


@pytest.mark.django_db
@pytest.mark.parametrize(
    "query, pinned",
    [
        ("?hq_server={pk}", True),
        ("", False),
        ("?hq_server=", False),
        ("?hq_server=abc", False),
        ("?hq_server=999999", False),  # no such server
    ],
)
def test_fixed_hq_server(rf, query, pinned):
    server = HQServerFactory()
    assert _fixed_hq_server(rf.post("/" + query.format(pk=server.pk))) == (server if pinned else None)
