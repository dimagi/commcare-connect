import datetime
from unittest.mock import patch

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from commcare_connect.opportunity.api.serializers.mobile import (
    AssignedTaskSerializer,
    CommCareAppSerializer,
    CompletedWorkSerializer,
    DeliveryProgressSerializer,
    OpportunityClaimSerializer,
    OpportunitySerializer,
    PaymentSerializer,
    PaymentUnitSerializer,
)
from commcare_connect.opportunity.models import (
    CompletedWorkStatus,
    Opportunity,
    OpportunityAccess,
    OpportunityClaim,
    OpportunityClaimLimit,
    Payment,
    PaymentUnit,
    PaymentUnitRate,
    UserInvite,
    UserInviteStatus,
    VisitReviewStatus,
    VisitValidationStatus,
)
from commcare_connect.opportunity.tests.factories import (
    AssessmentFactory,
    AssignedTaskFactory,
    CompletedModuleFactory,
    CompletedWorkFactory,
    DeliverUnitFactory,
    LearnModuleFactory,
    OpportunityAccessFactory,
    OpportunityClaimFactory,
    OpportunityClaimLimitFactory,
    OpportunityFactory,
    PaymentUnitFactory,
    UserInviteFactory,
    UserVisitFactory,
)
from commcare_connect.opportunity.utils.completed_work import update_status
from commcare_connect.organization.models import Organization
from commcare_connect.users.models import User
from commcare_connect.users.tests.factories import ConnectIdUserLinkFactory, MobileUserFactory
from commcare_connect.utils.error_codes import ErrorCodes


def _setup_opportunity_and_access(
    mobile_user: User, total_budget, end_date, budget_per_visit=10, org_amount=0, **opportunity_kwargs
):
    opportunity = OpportunityFactory(total_budget=total_budget, end_date=end_date, **opportunity_kwargs)
    PaymentUnitFactory(opportunity=opportunity, amount=budget_per_visit, max_total=100, org_amount=org_amount)
    opportunity_access = OpportunityAccessFactory(opportunity=opportunity, user=mobile_user)
    ConnectIdUserLinkFactory(
        user=mobile_user,
        commcare_username="test@ccc-test.commcarehq.org",
        domain=opportunity.deliver_app.cc_domain,
        hq_server=opportunity.hq_server,
    )
    return opportunity, opportunity_access


def _claimable_opportunity(mobile_user: User, **opportunity_kwargs):
    """An opportunity with budget and time left for `mobile_user` to claim, and their access to it."""
    return _setup_opportunity_and_access(
        mobile_user,
        total_budget=1000,
        end_date=datetime.date.today() + datetime.timedelta(days=100),
        **opportunity_kwargs,
    )


def test_claim_endpoint_success(mobile_user: User, api_client: APIClient):
    opportunity, opportunity_access = _claimable_opportunity(mobile_user)
    api_client.force_authenticate(mobile_user)
    response = api_client.post(f"/api/opportunity/{opportunity.id}/claim")
    assert response.status_code == 201
    claim = OpportunityClaim.objects.filter(opportunity_access=opportunity_access)
    assert claim.exists()


def _claim_with_invite(mobile_user, api_client, with_invite=True, **opportunity_kwargs):
    opportunity, access = _claimable_opportunity(mobile_user, **opportunity_kwargs)
    if with_invite:
        UserInviteFactory(opportunity=opportunity, opportunity_access=access, status=UserInviteStatus.invited)
    api_client.force_authenticate(mobile_user)
    response = api_client.post(f"/api/opportunity/{opportunity.id}/claim")
    access.refresh_from_db()
    return response, access


@pytest.mark.django_db
def test_claim_learn_less_accepts_invite(mobile_user: User, api_client: APIClient):
    response, access = _claim_with_invite(mobile_user, api_client, learn_app=None)

    assert response.status_code == 201
    assert OpportunityClaim.objects.filter(opportunity_access=access).exists()
    assert access.accepted is True
    assert access.date_learn_started is None
    assert UserInvite.objects.get(opportunity_access=access).status == UserInviteStatus.accepted


@pytest.mark.django_db
def test_claim_learn_less_without_invite_row(mobile_user: User, api_client: APIClient):
    response, access = _claim_with_invite(mobile_user, api_client, with_invite=False, learn_app=None)

    assert response.status_code == 201
    assert access.accepted is True


@pytest.mark.django_db
def test_claim_with_learn_app_does_not_accept_invite(mobile_user: User, api_client: APIClient):
    response, access = _claim_with_invite(mobile_user, api_client)

    assert response.status_code == 201
    assert access.accepted is False
    assert UserInvite.objects.get(opportunity_access=access).status == UserInviteStatus.invited


@pytest.mark.django_db
@pytest.mark.parametrize("learn_less, retries_hq_user", [(True, True), (False, False)])
def test_claim_retry_after_hq_failure(learn_less, retries_hq_user, mobile_user: User, api_client: APIClient):
    """A learn-less claim is the only place the worker's HQ user is made, so a retry after HQ failed must try
    again rather than answer "already claimed". Learn opportunities keep today's behaviour."""
    kwargs = {"learn_app": None} if learn_less else {}
    opportunity, _ = _claimable_opportunity(mobile_user, **kwargs)
    api_client.force_authenticate(mobile_user)
    url = f"/api/opportunity/{opportunity.id}/claim"
    with patch("commcare_connect.users.helpers.create_hq_user_and_link", return_value=False):
        assert api_client.post(url).status_code == 400

    with patch("commcare_connect.users.helpers.create_hq_user_and_link", return_value=True) as mock_create:
        response = api_client.post(url)

    assert response.status_code == 200
    assert mock_create.called is retries_hq_user


@pytest.mark.django_db
def test_claim_locks_the_workers_access(mobile_user: User, api_client: APIClient):
    """Concurrent retries of one learn-less claim would otherwise race to create the worker's HQ user link."""
    opportunity, access = _claimable_opportunity(mobile_user, learn_app=None)
    OpportunityClaimFactory(opportunity_access=access)
    api_client.force_authenticate(mobile_user)

    with CaptureQueriesContext(connection) as queries:
        api_client.post(f"/api/opportunity/{opportunity.id}/claim")

    access_table = OpportunityAccess._meta.db_table
    assert any(f'FOR UPDATE OF "{access_table}"' in query["sql"] for query in queries.captured_queries)


@pytest.mark.django_db
def test_claim_endpoint_budget_exhausted(opportunity: Opportunity, api_client: APIClient):
    pu = PaymentUnitFactory(opportunity=opportunity, amount=10, max_total=100)
    opportunity.total_budget = 10 * 100
    opportunity.total_budget += 100 * pu.org_amount
    opportunity.end_date = datetime.date.today() + datetime.timedelta(days=100)
    opportunity.save()

    mobile_user_1 = MobileUserFactory()
    opportunity_access_1 = OpportunityAccessFactory(opportunity=opportunity, user=mobile_user_1)
    ConnectIdUserLinkFactory(
        user=mobile_user_1,
        commcare_username="test_1@ccc-test.commcarehq.org",
        domain=opportunity.deliver_app.cc_domain,
        hq_server=opportunity.hq_server,
    )
    api_client.force_authenticate(mobile_user_1)
    response = api_client.post(f"/api/opportunity/{opportunity.id}/claim")
    assert response.status_code == 201
    claim = OpportunityClaim.objects.filter(opportunity_access=opportunity_access_1)
    assert claim.exists()

    mobile_user_2 = MobileUserFactory()
    OpportunityAccessFactory(opportunity=opportunity, user=mobile_user_2)
    ConnectIdUserLinkFactory(
        user=mobile_user_2,
        commcare_username="test_2@ccc-test.commcarehq.org",
        domain=opportunity.deliver_app.cc_domain,
        hq_server=opportunity.hq_server,
    )
    api_client.force_authenticate(mobile_user_2)
    response = api_client.post(f"/api/opportunity/{opportunity.id}/claim")
    assert response.status_code == 400
    assert response.json()["error_code"] == ErrorCodes.OPPORTUNITY_FULL


def test_claim_endpoint_already_claimed_opportunity(mobile_user: User, api_client: APIClient):
    response, opportunity_access = _claim_with_invite(mobile_user, api_client, with_invite=False)
    assert response.status_code == 201
    assert OpportunityClaim.objects.filter(opportunity_access=opportunity_access).exists()

    response = api_client.post(f"/api/opportunity/{opportunity_access.opportunity_id}/claim")
    assert response.status_code == 200
    assert response.data == "Opportunity is already claimed"


@pytest.mark.parametrize(
    "total_budget, days_until_end, budget_per_visit, error_code",
    [
        (1000, -100, 10, ErrorCodes.OPPORTUNITY_ENDED),
        # The budget doesn't cover a single visit.
        (1, 100, 2, ErrorCodes.OPPORTUNITY_FULL),
        # The budget covers one visit, but not the worker's full limit of 100 visits.
        (3, 100, 2, ErrorCodes.OPPORTUNITY_FULL),
    ],
    ids=["end_date_exceeded", "less_budget_than_visit", "budget_for_partial_limit"],
)
def test_claim_endpoint_rejects_claim(
    mobile_user: User, api_client: APIClient, total_budget, days_until_end, budget_per_visit, error_code
):
    opportunity, opportunity_access = _setup_opportunity_and_access(
        mobile_user,
        total_budget=total_budget,
        end_date=datetime.date.today() + datetime.timedelta(days=days_until_end),
        budget_per_visit=budget_per_visit,
    )
    api_client.force_authenticate(mobile_user)
    response = api_client.post(f"/api/opportunity/{opportunity.id}/claim")
    assert response.status_code == 400
    assert response.json()["error_code"] == error_code
    assert not OpportunityClaim.objects.filter(opportunity_access=opportunity_access).exists()


@pytest.mark.parametrize(
    "total_budget, org_amount, extra_payment_unit, existing_claim_visits, expected_status",
    [
        # One unit of 10 x 100 visits: the budget must cover all 1000.
        (1000, 0, False, 0, 201),
        (999, 0, False, 0, 400),
        # Org pay counts towards the budget: 10 + 2 per visit x 100 visits.
        (1000, 2, False, 0, 400),
        (1200, 2, False, 0, 201),
        # Every payment unit counts: an extra unit of (1 + 1) x 10 visits adds 20.
        (1019, 0, True, 0, 400),
        (1020, 0, True, 0, 201),
        # Only the budget left after existing claims counts: another worker holds 10 x 100 visits.
        (2000, 0, False, 100, 201),
        (1999, 0, False, 100, 400),
    ],
)
def test_claim_endpoint_requires_budget_for_full_limit(
    mobile_user: User,
    api_client: APIClient,
    total_budget,
    org_amount,
    extra_payment_unit,
    existing_claim_visits,
    expected_status,
):
    opportunity, opportunity_access = _setup_opportunity_and_access(
        mobile_user,
        total_budget=total_budget,
        end_date=datetime.date.today() + datetime.timedelta(days=100),
        org_amount=org_amount,
    )
    if existing_claim_visits:
        OpportunityClaimLimitFactory(
            opportunity_claim=OpportunityClaimFactory(
                opportunity_access=OpportunityAccessFactory(opportunity=opportunity)
            ),
            payment_unit=opportunity.paymentunit_set.get(),
            max_visits=existing_claim_visits,
        )
    if extra_payment_unit:
        PaymentUnitFactory(opportunity=opportunity, amount=1, org_amount=1, max_total=10)

    api_client.force_authenticate(mobile_user)
    response = api_client.post(f"/api/opportunity/{opportunity.id}/claim")

    assert response.status_code == expected_status
    if expected_status == 400:
        assert response.json()["error_code"] == ErrorCodes.OPPORTUNITY_FULL
        assert not OpportunityClaim.objects.filter(opportunity_access=opportunity_access).exists()
    else:
        _assert_full_claim_limits(opportunity, opportunity_access)


def _assert_full_claim_limits(opportunity: Opportunity, opportunity_access: OpportunityAccess):
    claim = OpportunityClaim.objects.get(opportunity_access=opportunity_access)
    limits = {limit.payment_unit_id: limit.max_visits for limit in claim.opportunityclaimlimit_set.all()}
    assert limits == {pu.id: pu.max_total for pu in opportunity.paymentunit_set.all()}


@pytest.mark.django_db
def test_learn_progress_endpoint(mobile_user: User, api_client: APIClient):
    opportunity, opportunity_access = _claimable_opportunity(mobile_user)
    learn_module = LearnModuleFactory(slug="module_1", app=opportunity.learn_app)
    CompletedModuleFactory(
        module=learn_module, user=mobile_user, opportunity=opportunity, opportunity_access=opportunity_access
    )
    AssessmentFactory(
        user=mobile_user,
        app=opportunity.learn_app,
        opportunity=opportunity,
        opportunity_access=opportunity_access,
        score=100,
        passed=True,
    )
    api_client.force_authenticate(mobile_user)
    response = api_client.get(f"/api/opportunity/{opportunity.id}/learn_progress")
    assert response.status_code == 200
    assert "completed_modules" in response.data
    assert len(response.data["completed_modules"]) == 1
    assert "assessments" in response.data
    assert len(response.data["assessments"]) == 1
    assert list(response.data["completed_modules"][0].keys()) == ["module", "date", "duration", "id"]
    assert list(response.data["assessments"][0].keys()) == ["date", "score", "passing_score", "passed", "id"]


@pytest.mark.parametrize(
    "opportunity",
    [
        {
            "verification_flags": {
                "form_submission_start": datetime.time(10, 0),
                "form_submission_end": datetime.time(14, 0),
            }
        }
    ],
    indirect=True,
)
def test_opportunity_list_endpoint(
    mobile_user_with_connect_link: User,
    api_client: APIClient,
    opportunity: Opportunity,
):
    api_client.force_authenticate(mobile_user_with_connect_link)
    response = api_client.get("/api/opportunity/")
    assert response.status_code == 200
    assert len(response.data) == 1
    assert response.data[0].keys() == OpportunitySerializer().get_fields().keys()
    assert response.data[0]["deliver_app"].keys() == CommCareAppSerializer().get_fields().keys()
    assert response.data[0]["learn_app"].keys() == CommCareAppSerializer().get_fields().keys()
    assert response.data[0]["claim"].keys() == OpportunityClaimSerializer().get_fields().keys()
    payment_units = opportunity.paymentunit_set.all()
    assert response.data[0]["max_visits_per_user"] == sum([pu.max_total for pu in payment_units])
    assert response.data[0]["daily_max_visits_per_user"] == sum([pu.max_daily for pu in payment_units])
    assert response.data[0]["budget_per_visit"] == sum([pu.amount for pu in payment_units])
    claim_limits = OpportunityClaimLimit.objects.filter(opportunity_claim__opportunity_access__opportunity=opportunity)
    assert response.data[0]["claim"]["max_payments"] == sum([cl.max_visits for cl in claim_limits])
    verification_flags = opportunity.opportunityverificationflags
    assert response.data[0]["verification_flags"]["form_submission_start"] == str(
        verification_flags.form_submission_start
    )
    assert response.data[0]["verification_flags"]["form_submission_end"] == str(verification_flags.form_submission_end)
    payment_units = response.data[0]["payment_units"]

    payment_unit_fields = ["id", "payment_unit_id", "name", "max_total", "max_daily", "amount", "end_date"]
    assert all(all(field in unit for field in payment_unit_fields) for unit in payment_units)


@pytest.mark.django_db
def test_opportunity_list_endpoint_serves_the_active_pay_rate(
    mobile_user_with_connect_link: User, api_client: APIClient, opportunity: Opportunity
):
    units = list(opportunity.paymentunit_set.order_by("pk"))
    for unit in units:
        unit.pay_rates.update(flw_amount=unit.amount + 7)
    api_client.force_authenticate(mobile_user_with_connect_link)

    (data,) = api_client.get("/api/opportunity/").data

    assert [unit["amount"] for unit in data["payment_units"]] == [unit.amount + 7 for unit in units]
    assert data["budget_per_visit"] == sum(unit.amount + 7 for unit in units)
    assert data["budget_per_user"] == sum(unit.max_total * (unit.amount + 7) for unit in units)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "headers, expected_max_daily, expected_daily_max_visits_per_user",
    [
        pytest.param({}, [5, 1], 6, id="default_version"),
        pytest.param({"HTTP_ACCEPT": "application/json; version=1.0"}, [5, 1], 6, id="v1"),
        pytest.param({"HTTP_ACCEPT": "application/json; version=2.0"}, [5, None], -1, id="v2"),
    ],
)
def test_opportunity_list_endpoint_payment_unit_without_daily_limit(
    mobile_user_with_connect_link: User,
    api_client: APIClient,
    opportunity: Opportunity,
    headers,
    expected_max_daily,
    expected_daily_max_visits_per_user,
):
    capped, uncapped = opportunity.paymentunit_set.order_by("pk")
    PaymentUnit.objects.filter(pk=capped.pk).update(max_daily=5, max_total=20, display_name="Home visit")
    PaymentUnit.objects.filter(pk=uncapped.pk).update(max_daily=None, max_total=1)
    api_client.force_authenticate(mobile_user_with_connect_link)

    response = api_client.get("/api/opportunity/", **headers)

    assert response.status_code == 200
    assert [unit["max_daily"] for unit in response.data[0]["payment_units"]] == expected_max_daily
    assert [unit["display_name"] for unit in response.data[0]["payment_units"]] == ["Home visit", ""]
    assert response.data[0]["daily_max_visits_per_user"] == expected_daily_max_visits_per_user


@pytest.mark.django_db
@pytest.mark.parametrize(
    "max_dailies, expected_daily_max_visits_per_user",
    [
        pytest.param([5, 3], 8, id="all_units_capped"),
        pytest.param([None, None], -1, id="no_units_capped"),
        pytest.param([], -1, id="no_payment_units"),
    ],
)
def test_opportunity_list_endpoint_v2_daily_max(
    mobile_user_with_connect_link: User,
    api_client: APIClient,
    opportunity: Opportunity,
    max_dailies,
    expected_daily_max_visits_per_user,
):
    units = opportunity.paymentunit_set.order_by("pk")
    if not max_dailies:
        PaymentUnitRate.objects.filter(payment_unit__in=units).delete()
        units.delete()
    for unit, max_daily in zip(units, max_dailies):
        PaymentUnit.objects.filter(pk=unit.pk).update(max_daily=max_daily)
    api_client.force_authenticate(mobile_user_with_connect_link)

    response = api_client.get("/api/opportunity/", HTTP_ACCEPT="application/json; version=2.0")

    assert response.status_code == 200
    assert response.data[0]["daily_max_visits_per_user"] == expected_daily_max_visits_per_user


@pytest.mark.django_db
def test_payment_unit_serializer_keeps_null_daily_limit(opportunity):
    # The data export reuses this serializer and must not imply a daily limit that doesn't exist
    unit = PaymentUnitFactory(opportunity=opportunity, max_daily=None, max_total=1)

    assert PaymentUnitSerializer(unit).data["max_daily"] is None


@pytest.mark.django_db
def test_commcare_app_serializer_install_url_fetches_latest_version(opportunity):
    app = opportunity.learn_app

    assert CommCareAppSerializer(app).data["install_url"] == (
        f"{app.hq_server.url}/a/{app.cc_domain}/apps/download/{app.cc_app_id}/media_profile.ccpr?latest=true"
    )


@pytest.mark.django_db
def test_opportunity_list_endpoint_excludes_archived(
    mobile_user_with_connect_link: User,
    api_client: APIClient,
    opportunity: Opportunity,
):
    opportunity.archived = True
    opportunity.save()
    api_client.force_authenticate(mobile_user_with_connect_link)
    response = api_client.get("/api/opportunity/")
    assert response.status_code == 200
    assert len(response.data) == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    "headers",
    [
        pytest.param({}, id="default_version"),
        pytest.param({"HTTP_ACCEPT": "application/json; version=1.0"}, id="v1"),
        pytest.param({"HTTP_ACCEPT": "application/json; version=2.0"}, id="v2"),
    ],
)
def test_opportunity_list_includes_learn_less(headers, mobile_user, api_client, opportunity):
    """Learn-less opportunities go to every app version whether or not learn_less_opportunities is on: the flag only
    decides who can create them."""
    learn_less = OpportunityFactory(learn_app=None)
    for opp in (opportunity, learn_less):
        OpportunityAccessFactory(opportunity=opp, user=mobile_user)
    api_client.force_authenticate(mobile_user)

    response = api_client.get("/api/opportunity/", **headers)

    assert response.status_code == 200
    data = {opp["id"]: opp for opp in response.data}
    assert set(data) == {opportunity.id, learn_less.id}
    assert data[learn_less.id]["learn_app"] is None
    assert data[learn_less.id]["learn_progress"] is None
    assert data[learn_less.id]["deliver_app"]["cc_app_id"] == learn_less.deliver_app.cc_app_id
    assert data[opportunity.id]["learn_progress"].keys() == {"total_modules", "completed_modules"}


def test_delivery_progress_endpoint(
    mobile_user_with_connect_link: User, api_client: APIClient, worker_access: OpportunityAccess
):
    access = worker_access
    opportunity = access.opportunity
    completed_work = CompletedWorkFactory(
        opportunity_access=access, status=CompletedWorkStatus.pending, saved_completed_count=1
    )
    UserVisitFactory.create(
        opportunity=opportunity,
        user=mobile_user_with_connect_link,
        status=VisitValidationStatus.pending,
        opportunity_access=access,
        completed_work=completed_work,
        flag_reason={
            "flags": [
                ["duration", "The form was completed too quickly."],
                ["attachment_missing", "Form was submitted without attachments."],
            ]
        },
    )
    api_client.force_authenticate(mobile_user_with_connect_link)
    response = api_client.get(f"/api/opportunity/{opportunity.id}/delivery_progress")

    assert response.status_code == 200
    assert response.data.keys() == DeliveryProgressSerializer().get_fields().keys()
    assert len(response.data["deliveries"]) == 1
    assert len(response.data["payments"]) == 0
    assert response.data["deliveries"][0].keys() == CompletedWorkSerializer().get_fields().keys()

    assert response.data["deliveries"][0]["flags"] == {
        "duration": "The form was completed too quickly.",
        "attachment_missing": "Form was submitted without attachments.",
    }
    Payment.objects.create(amount=10, date_paid=datetime.date.today(), opportunity_access=access)
    response = api_client.get(f"/api/opportunity/{opportunity.id}/delivery_progress")
    assert response.status_code == 200
    assert len(response.data["payments"]) == 1
    assert response.data["payments"][0].keys() == PaymentSerializer().get_fields().keys()


@pytest.fixture
def worker_access(mobile_user_with_connect_link, opportunity):
    return OpportunityAccess.objects.get(user=mobile_user_with_connect_link, opportunity=opportunity)


def test_delivery_progress_hides_work_until_optional_unit_delivered(worker_access: OpportunityAccess):
    payment_unit = PaymentUnitFactory(opportunity=worker_access.opportunity)
    required_unit, optional_unit = (
        DeliverUnitFactory(payment_unit=payment_unit, optional=optional) for optional in (False, True)
    )
    work = CompletedWorkFactory(opportunity_access=worker_access, payment_unit=payment_unit)

    def add_approved_visit(deliver_unit):
        UserVisitFactory(
            deliver_unit=deliver_unit,
            completed_work=work,
            status=VisitValidationStatus.approved,
            review_status=VisitReviewStatus.agree,
        )
        update_status(worker_access.completedwork_set.all(), worker_access)

    add_approved_visit(required_unit)
    assert DeliveryProgressSerializer().get_deliveries(worker_access) == []

    add_approved_visit(optional_unit)
    deliveries = DeliveryProgressSerializer().get_deliveries(worker_access)
    assert [(d["id"], d["status"]) for d in deliveries] == [(work.id, CompletedWorkStatus.approved)]


@pytest.mark.parametrize(
    "status, saved_completed_count, visible",
    [
        (CompletedWorkStatus.pending, 0, False),
        (CompletedWorkStatus.pending, 1, True),
        (CompletedWorkStatus.rejected, 0, True),
        (CompletedWorkStatus.incomplete, 1, False),
        (CompletedWorkStatus.over_limit, 1, False),
    ],
)
def test_delivery_progress_deliveries_filter(worker_access, status, saved_completed_count, visible):
    CompletedWorkFactory(opportunity_access=worker_access, status=status, saved_completed_count=saved_completed_count)

    deliveries = DeliveryProgressSerializer().get_deliveries(worker_access)
    assert [d["status"] for d in deliveries] == ([status] if visible else [])


def test_delivery_progress_no_assigned_tasks(
    mobile_user_with_connect_link: User, api_client: APIClient, opportunity: Opportunity
):
    api_client.force_authenticate(mobile_user_with_connect_link)
    response = api_client.get(f"/api/opportunity/{opportunity.id}/delivery_progress")
    assert response.status_code == 200
    assert response.data["assigned_tasks"] == []


def test_delivery_progress_assigned_tasks_filtered_by_user(
    mobile_user_with_connect_link: User, api_client: APIClient, opportunity: Opportunity
):
    access = OpportunityAccess.objects.get(user=mobile_user_with_connect_link, opportunity=opportunity)
    api_client.force_authenticate(mobile_user_with_connect_link)

    assigned_tasks = AssignedTaskFactory.create_batch(3, opportunity_access=access, task_type__opportunity=opportunity)
    # OpportunityAccessFactory creates a new auto-generated mobile user via MobileUserFactory,
    # so other_access belongs to a different user than mobile_user_with_connect_link.
    other_access = OpportunityAccessFactory(opportunity=opportunity)
    AssignedTaskFactory.create_batch(2, opportunity_access=other_access, task_type__opportunity=opportunity)

    response = api_client.get(f"/api/opportunity/{opportunity.id}/delivery_progress")
    assert response.status_code == 200
    assert len(response.data["assigned_tasks"]) == 3
    assigned_tasks_by_id = {str(at.assigned_task_id): at for at in assigned_tasks}
    for assigned_task_data in response.data["assigned_tasks"]:
        assert assigned_task_data.keys() == AssignedTaskSerializer().get_fields().keys()
        assigned_task = assigned_tasks_by_id[assigned_task_data["assigned_task_id"]]
        assert assigned_task_data["task_name"] == assigned_task.task_type.name
        assert assigned_task_data["task_description"] == assigned_task.task_type.description
        assert assigned_task_data["task_mode"] == assigned_task.task_type.mode
        assert assigned_task_data["slug"] == assigned_task.task_type.slug
        assert assigned_task_data["status"] == assigned_task.status
        assert assigned_task_data["due_date"] == str(assigned_task.due_date)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "endpoint_func, payload_func",
    [
        # Single payment
        (lambda payment: f"/api/payment/{payment.pk}/confirm", lambda payment: {"confirmed": "true"}),
        # Bulk payment
        (
            lambda payment: "/api/payment/confirm",
            lambda payment: {"payments": [{"id": payment.pk, "confirmed": "true"}]},
        ),
    ],
)
class TestConfirmPaymentView:
    def test_confirm_payment_for_opp_user(
        self,
        mobile_user_with_connect_link: User,
        api_client: APIClient,
        opportunity: Opportunity,
        endpoint_func,
        payload_func,
    ):
        access = OpportunityAccess.objects.get(user=mobile_user_with_connect_link, opportunity=opportunity)
        api_client.force_authenticate(mobile_user_with_connect_link)
        payment = Payment.objects.create(amount=10, date_paid=datetime.date.today(), opportunity_access=access)
        response = api_client.get(f"/api/opportunity/{opportunity.id}/delivery_progress")
        assert response.status_code == 200
        assert len(response.data["payments"]) == 1
        assert response.data["payments"][0]["confirmed"] is False

        # test confirmation
        response = api_client.post(endpoint_func(payment), payload_func(payment), format="json")
        assert response.status_code == 200
        response = api_client.get(f"/api/opportunity/{opportunity.id}/delivery_progress")
        assert response.status_code == 200
        payment_data = response.data["payments"][0]
        assert payment_data["confirmed"] is True
        assert payment_data["confirmation_date"] is not None

        # test undo
        undo_payload = (
            {"confirmed": "false"}
            if "payments" not in payload_func(payment)
            else {"payments": [{"id": payment.pk, "confirmed": "false"}]}
        )
        response = api_client.post(endpoint_func(payment), undo_payload, format="json")
        assert response.status_code == 200
        response = api_client.get(f"/api/opportunity/{opportunity.id}/delivery_progress")
        assert response.status_code == 200
        payment_data = response.data["payments"][0]
        assert payment_data["confirmed"] is False

    def test_confirm_payment_for_nm_org(
        self,
        program_manager_org_user_admin: User,
        program_manager_org: Organization,
        api_client: APIClient,
        endpoint_func,
        payload_func,
    ):
        api_client.force_authenticate(program_manager_org_user_admin)
        payment = Payment.objects.create(amount=10, date_paid=datetime.date.today(), organization=program_manager_org)

        assert not payment.confirmed
        assert payment.confirmation_date is None

        # # test confirmation
        response = api_client.post(endpoint_func(payment), payload_func(payment), format="json")
        assert response.status_code == 200

        payment.refresh_from_db()
        assert payment.confirmed
        assert payment.confirmation_date is not None

    def test_confirm_payment_unauthorized(
        self,
        mobile_user: User,
        api_client: APIClient,
        endpoint_func,
        payload_func,
    ):
        other_user = MobileUserFactory()
        api_client.force_authenticate(mobile_user)
        payment = Payment.objects.create(
            amount=10, date_paid=datetime.date.today(), opportunity_access=OpportunityAccessFactory(user=other_user)
        )
        response = api_client.post(endpoint_func(payment), payload_func(payment), format="json")
        assert response.status_code == 404

    def test_confirm_payment_unauthenticated(
        self,
        mobile_user: User,
        api_client: APIClient,
        opportunity: Opportunity,
        endpoint_func,
        payload_func,
    ):
        access = OpportunityAccessFactory(user=mobile_user, opportunity=opportunity)
        payment = Payment.objects.create(
            amount=10,
            date_paid=datetime.date.today(),
            opportunity_access=access,
        )

        response = api_client.post(endpoint_func(payment), payload_func(payment), format="json")

        assert response.status_code == 401

    def test_confirm_payment_invalid_flag(
        self,
        mobile_user_with_connect_link: User,
        api_client: APIClient,
        opportunity: Opportunity,
        endpoint_func,
        payload_func,
    ):
        access = OpportunityAccess.objects.get(user=mobile_user_with_connect_link, opportunity=opportunity)
        api_client.force_authenticate(mobile_user_with_connect_link)
        payment = Payment.objects.create(amount=10, date_paid=datetime.date.today(), opportunity_access=access)

        invalid_payload = (
            {"confirmed": "yes"}
            if "payments" not in payload_func(payment)
            else {"payments": [{"id": payment.pk, "confirmed": "yes"}]}
        )
        response = api_client.post(endpoint_func(payment), invalid_payload, format="json")
        assert response.status_code == 400
        assert response.data["error_code"] == ErrorCodes.INVALID_FLAG


@pytest.mark.django_db
def test_confirm_payment_request_v2(
    mobile_user_with_connect_link: User,
    api_client: APIClient,
    opportunity: Opportunity,
):
    access = OpportunityAccess.objects.get(user=mobile_user_with_connect_link, opportunity=opportunity)
    api_client.force_authenticate(mobile_user_with_connect_link)
    payment = Payment.objects.create(amount=10, date_paid=datetime.date.today(), opportunity_access=access)

    # Single
    endpoint = f"/api/payment/{payment.payment_id}/confirm"
    payload = {"confirmed": "true"}
    response = api_client.post(
        endpoint,
        payload,
        format="json",
        HTTP_ACCEPT="application/json; version=2.0",
    )
    assert response.status_code == 200

    # Bulk
    endpoint = "/api/payment/confirm"
    payload = {
        "payments": [
            {"id": str(payment.payment_id), "confirmed": "true"},
        ],
    }
    response = api_client.post(
        endpoint,
        payload,
        format="json",
        HTTP_ACCEPT="application/json; version=2.0",
    )
    assert response.status_code == 200
