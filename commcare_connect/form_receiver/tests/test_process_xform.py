import datetime
from contextlib import ExitStack, contextmanager
from unittest import mock

import pytest
from django.utils.timezone import now

from commcare_connect.form_receiver.exceptions import ProcessingError
from commcare_connect.form_receiver.processor import (
    ASSESSMENT_JSONPATH,
    _get_matching_blocks,
    check_visit_over_limit,
    get_or_create_learn_module,
    process_assessments,
    process_deliver_form,
    process_learn_form,
    process_task_modules,
)
from commcare_connect.form_receiver.tests.xforms import (
    AssessmentStubFactory,
    DeliverUnitStubFactory,
    LearnModuleJsonFactory,
    TaskJsonFactory,
    get_form_model,
)
from commcare_connect.opportunity.models import (
    AssignedTask,
    AssignedTaskStatus,
    DeliverUnit,
    OpportunityAccess,
    OpportunityClaim,
    OpportunityClaimLimit,
    OverLimitReasonChoices,
    PaymentUnit,
    TaskType,
)
from commcare_connect.opportunity.tests.factories import (
    CommCareAppFactory,
    LearnModuleFactory,
    OpportunityAccessFactory,
)

LEARN_PROCESSOR_PATCHES = [
    "commcare_connect.form_receiver.processor.process_learn_modules",
    "commcare_connect.form_receiver.processor.process_assessments",
]

DELIVER_PROCESSOR_PATCHES = [
    "commcare_connect.form_receiver.processor.process_deliver_unit",
    "commcare_connect.form_receiver.processor.process_task_modules",
]


def test_process_learn_form_no_matching_blocks():
    with (
        mock.patch("commcare_connect.form_receiver.processor.process_learn_modules") as process_learn_modules,
        mock.patch("commcare_connect.form_receiver.processor.process_assessments") as process_assessments,
    ):
        process_learn_form(None, get_form_model(), None, None)
    assert process_learn_modules.call_count == 0
    assert process_assessments.call_count == 0


@pytest.mark.parametrize(
    "stub_factory, expected_learn_module_calls, expected_assessment_calls",
    [
        pytest.param(LearnModuleJsonFactory, 1, 0, id="learn_module"),
        pytest.param(AssessmentStubFactory, 0, 1, id="assessment"),
    ],
)
def test_process_learn_form_dispatches_block(stub_factory, expected_learn_module_calls, expected_assessment_calls):
    xform = get_form_model(form_block=stub_factory().json)
    with patch_multiple(*LEARN_PROCESSOR_PATCHES) as [process_learn_module, process_assessment]:
        process_learn_form(None, xform, None, None)
    assert process_learn_module.call_count == expected_learn_module_calls
    assert process_assessment.call_count == expected_assessment_calls


@pytest.mark.parametrize(
    "stub_factory, expected_deliver_unit_calls",
    [
        pytest.param(DeliverUnitStubFactory, 1, id="deliver_unit"),
        pytest.param(None, 0, id="no_matches"),
    ],
)
def test_process_deliver_form(stub_factory, expected_deliver_unit_calls):
    xform = get_form_model(form_block=stub_factory().json if stub_factory else None)
    with patch_multiple(*DELIVER_PROCESSOR_PATCHES) as [process_deliver_unit, process_task_module]:
        process_deliver_form(None, xform, None, None)
    assert process_deliver_unit.call_count == expected_deliver_unit_calls
    assert process_task_module.call_count == 0


@pytest.mark.django_db
class TestProcessTaskModules:
    @pytest.fixture
    def task_module_context(self, mobile_user_with_connect_link, opportunity):
        access = OpportunityAccess.objects.get(user=mobile_user_with_connect_link, opportunity=opportunity)
        existing_last_active = now()
        access.last_active = existing_last_active
        access.save(update_fields=["last_active"])
        return {
            "user": mobile_user_with_connect_link,
            "opportunity": opportunity,
            "access": access,
            "xform": get_form_model(),
            "existing_last_active": existing_last_active,
        }

    def _process(self, context, blocks):
        process_task_modules(
            context["user"],
            context["xform"],
            context["opportunity"].deliver_app,
            context["opportunity"],
            blocks,
        )

    def _assert_last_active_unchanged(self, context):
        context["access"].refresh_from_db()
        assert context["access"].last_active == context["existing_last_active"]

    def test_updates_assigned_tasks(self, task_module_context):
        context = task_module_context
        earlier_last_active = now() - datetime.timedelta(days=2)
        context["access"].last_active = earlier_last_active
        context["access"].save(update_fields=["last_active"])
        context["existing_last_active"] = earlier_last_active

        task_type = TaskType.objects.create(
            app=context["opportunity"].deliver_app,
            slug="task-one",
            name="Task 1",
            description="desc",
        )
        assigned_task = AssignedTask.objects.create(
            task_type=task_type,
            opportunity_access=context["access"],
            completed_at=now() - datetime.timedelta(days=1),
            duration=datetime.timedelta(minutes=5),
            xform_id=None,
            status=AssignedTaskStatus.ASSIGNED,
            due_date=now() + datetime.timedelta(days=7),
        )

        task_block = TaskJsonFactory(id=task_type.slug).json
        context["xform"] = get_form_model(form_block=task_block)

        self._process(context, [task_block["task"]])

        assigned_task.refresh_from_db()
        context["access"].refresh_from_db()

        assert assigned_task.status == AssignedTaskStatus.COMPLETED
        assert assigned_task.xform_id == context["xform"].id
        assert assigned_task.completed_at == context["xform"].metadata.timeEnd
        assert assigned_task.duration == context["xform"].metadata.duration

    def test_completion_updates_date_modified(self, task_module_context):
        context = task_module_context
        task_type = TaskType.objects.create(
            app=context["opportunity"].deliver_app,
            slug="task-one",
            name="Task 1",
            description="desc",
        )
        assigned_task = AssignedTask.objects.create(
            task_type=task_type,
            opportunity_access=context["access"],
            xform_id=None,
            status=AssignedTaskStatus.ASSIGNED,
            due_date=now() + datetime.timedelta(days=7),
        )
        original_date_modified = assigned_task.date_modified

        task_block = TaskJsonFactory(id=task_type.slug).json
        context["xform"] = get_form_model(form_block=task_block)

        completion_time = original_date_modified + datetime.timedelta(hours=1)
        with mock.patch("django.utils.timezone.now", return_value=completion_time):
            self._process(context, [task_block["task"]])

        assigned_task.refresh_from_db()
        assert assigned_task.status == AssignedTaskStatus.COMPLETED
        assert assigned_task.date_modified == completion_time

    def test_missing_task(self, task_module_context):
        task_block = TaskJsonFactory(id="unknown-task").json["task"]
        self._process(task_module_context, [task_block])
        assert AssignedTask.objects.filter(opportunity_access=task_module_context["access"]).count() == 0
        self._assert_last_active_unchanged(task_module_context)

    def test_unassigned_task(self, task_module_context):
        opportunity = task_module_context["opportunity"]
        task_type = TaskType.objects.create(
            app=opportunity.deliver_app,
            slug="needs-assignment",
            name="Needs Assignment",
            description="desc",
        )
        other_access = OpportunityAccessFactory(opportunity=opportunity)
        AssignedTask.objects.create(
            task_type=task_type,
            opportunity_access=other_access,
            completed_at=now(),
            duration=datetime.timedelta(minutes=5),
            xform_id=None,
            status=AssignedTaskStatus.ASSIGNED,
            due_date=now() + datetime.timedelta(days=7),
        )
        task_block = TaskJsonFactory(id=task_type.slug).json["task"]
        self._process(task_module_context, [task_block])
        assert AssignedTask.objects.filter(opportunity_access=task_module_context["access"]).count() == 0
        self._assert_last_active_unchanged(task_module_context)

    def test_already_assigned_task(self, task_module_context):
        context_access = task_module_context["access"]
        opportunity = task_module_context["opportunity"]
        task_type = TaskType.objects.create(
            app=opportunity.deliver_app,
            slug="already-completed-task",
            name="Completed Task",
            description="desc",
        )
        existing_assigned_task = AssignedTask.objects.create(
            task_type=task_type,
            opportunity_access=context_access,
            completed_at=now(),
            duration=datetime.timedelta(minutes=5),
            xform_id="existing-form-id",
            status=AssignedTaskStatus.COMPLETED,
            due_date=now() + datetime.timedelta(days=7),
        )
        task_block = TaskJsonFactory(id=task_type.slug).json["task"]
        self._process(task_module_context, [task_block, {"name": "missing @id"}])
        existing_assigned_task.refresh_from_db()
        assert existing_assigned_task.status == AssignedTaskStatus.COMPLETED
        assert existing_assigned_task.xform_id == "existing-form-id"
        assert AssignedTask.objects.filter(opportunity_access=context_access).count() == 1
        self._assert_last_active_unchanged(task_module_context)


@pytest.mark.django_db
@mock.patch("commcare_connect.form_receiver.processor.notify_user_for_scored_assessment.delay")
def test_process_assessments(notification_patch, django_capture_on_commit_callbacks):
    app = CommCareAppFactory()
    opportunity_access = OpportunityAccessFactory()
    assessment_form = AssessmentStubFactory().json
    xform = get_form_model(form_block=assessment_form)
    matches = _get_matching_blocks(ASSESSMENT_JSONPATH, xform)

    with django_capture_on_commit_callbacks(execute=True):
        process_assessments(
            opportunity_access.user,
            xform,
            app,
            opportunity_access.opportunity,
            matches,
        )

    user_assessment = opportunity_access.user.assessments.first()

    assert notification_patch.call_count == 1
    notification_patch.assert_called_with(user_assessment.pk)


@contextmanager
def patch_multiple(*args):
    with ExitStack() as stack:
        patches = [stack.enter_context(mock.patch(arg)) for arg in args]
        yield patches


TODAY = datetime.date(2026, 6, 15)
FUTURE = TODAY + datetime.timedelta(days=10)
PAST = TODAY - datetime.timedelta(days=1)


@pytest.mark.parametrize(
    "optional, claim_end_date, claim_limit_end_date, max_daily, max_visits, expected_reasons",
    [
        (False, FUTURE, FUTURE, 5, 10, []),
        (False, TODAY, TODAY, 5, 10, []),
        (False, FUTURE, None, 5, 10, []),
        (False, PAST, FUTURE, 5, 10, [OverLimitReasonChoices.claim_ended]),
        (False, FUTURE, PAST, 5, 10, [OverLimitReasonChoices.claim_limit_ended]),
        (False, FUTURE, FUTURE, 5, 2, [OverLimitReasonChoices.max_visits]),
        (False, FUTURE, FUTURE, 1, 10, [OverLimitReasonChoices.max_daily]),
        # Every limit that applies is recorded, widest first
        (
            False,
            FUTURE,
            FUTURE,
            1,
            2,
            [OverLimitReasonChoices.max_visits, OverLimitReasonChoices.max_daily],
        ),
        (
            False,
            PAST,
            PAST,
            5,
            10,
            [OverLimitReasonChoices.claim_ended, OverLimitReasonChoices.claim_limit_ended],
        ),
        (
            False,
            PAST,
            PAST,
            1,
            2,
            [
                OverLimitReasonChoices.claim_ended,
                OverLimitReasonChoices.claim_limit_ended,
                OverLimitReasonChoices.max_visits,
                OverLimitReasonChoices.max_daily,
            ],
        ),
        # Only the end dates apply to optional units, though the counts are at both limits
        (True, FUTURE, FUTURE, 1, 2, []),
        (
            True,
            PAST,
            PAST,
            1,
            2,
            [OverLimitReasonChoices.claim_ended, OverLimitReasonChoices.claim_limit_ended],
        ),
    ],
)
def test_check_visit_over_limit(
    optional, claim_end_date, claim_limit_end_date, max_daily, max_visits, expected_reasons
):
    counts = {"daily": 1, "total": 2}
    is_over_limit, reasons = check_visit_over_limit(
        TODAY,
        OpportunityClaim(end_date=claim_end_date),
        OpportunityClaimLimit(end_date=claim_limit_end_date, max_visits=max_visits),
        DeliverUnit(optional=optional, payment_unit=PaymentUnit(max_daily=max_daily)),
        counts,
    )
    assert is_over_limit == bool(expected_reasons)
    assert reasons == expected_reasons


@pytest.mark.django_db
def test_get_or_create_learn_module_skips_estimates_for_existing_module(caplog):
    module = LearnModuleFactory(time_estimate=1, time_estimate_minutes=10)
    module_data = LearnModuleJsonFactory(id=module.slug, time_estimate=1, time_estimate_minutes=150).json["module"]

    assert get_or_create_learn_module(module.app, module_data) == module
    assert caplog.text == ""


@pytest.mark.django_db
def test_get_or_create_learn_module_requires_a_time_estimate():
    module_data = LearnModuleJsonFactory(time_estimate=None, time_estimate_minutes=None).json["module"]

    with pytest.raises(ProcessingError, match="has no time estimate"):
        get_or_create_learn_module(CommCareAppFactory(), module_data)
