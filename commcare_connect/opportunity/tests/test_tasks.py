import datetime
import importlib
import uuid
from decimal import Decimal
from unittest import mock

import httpx
import pytest
from celery.exceptions import Retry
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.utils.timezone import now
from tablib import Dataset

from commcare_connect.connect_id_client.models import ConnectIdUser, Message
from commcare_connect.microplanning.tests.factories import WorkAreaInaccessibilityRequestFactory
from commcare_connect.opportunity.app_xml import DeliverUnit as AppDeliverUnit
from commcare_connect.opportunity.models import (
    AudioAttachment,
    BilledEntity,
    BlobMeta,
    CompletedWorkInvoice,
    CompletedWorkStatus,
    DeliverUnit,
    ExchangeRate,
    InvoiceStatus,
    Opportunity,
    OpportunityAccess,
    OpportunityActiveEvent,
    PaymentInvoice,
    UserInvite,
)
from commcare_connect.opportunity.tasks import (
    OPPORTUNITY_AUTO_ARCHIVE_DAYS,
    _get_inactive_message,
    add_connect_users,
    auto_archive_test_opportunities,
    auto_deactivate_ended_opportunities,
    bulk_update_visit_status_task,
    download_inaccessibility_request_attachments,
    download_user_visit_attachments,
    generate_automated_service_delivery_invoice,
    generate_deliver_status_export,
    generate_invoice_pdf_zip_export,
    generate_invoice_summary_export,
    generate_payment_export,
    generate_review_visit_export,
    generate_user_status_export,
    generate_visit_export,
    notify_user_for_scored_assessment,
    save_export,
    send_notification_inactive_users,
    send_payment_notification,
    send_task_assignment_notification,
    send_task_completion_notification,
    sync_learn_modules_and_deliver_units,
)
from commcare_connect.opportunity.tests.factories import (
    AssessmentFactory,
    AssignedTaskFactory,
    BilledEntityFactory,
    CompletedModuleFactory,
    CompletedWorkFactory,
    CompletedWorkInvoiceFactory,
    LearnModuleFactory,
    OpportunityAccessFactory,
    OpportunityClaimFactory,
    OpportunityFactory,
    PaymentFactory,
    PaymentInvoiceFactory,
    PaymentUnitFactory,
    TaskTypeFactory,
    UserVisitFactory,
)
from commcare_connect.opportunity.visit_import import bulk_update_visit_status
from commcare_connect.users.models import User


class TestConnectUserCreation:
    @pytest.mark.django_db
    def test_add_connect_user(self, httpx_mock):
        opportunity = OpportunityFactory()
        PaymentUnitFactory(opportunity=opportunity)
        with (
            mock.patch("commcare_connect.opportunity.tasks.fetch_users") as fetch_users,
            mock.patch("commcare_connect.opportunity.tasks.invite_user"),
        ):
            fetch_users.return_value = [
                ConnectIdUser(username="test", phone_number="+15555555555", name="a"),
                ConnectIdUser(username="test2", phone_number="+12222222222", name="b"),
            ]
            add_connect_users(["+15555555555", "+12222222222"], opportunity.id)

        user_list = User.objects.filter(username="test")
        assert len(user_list) == 1
        user = user_list[0]
        assert user.name == "a"
        assert user.phone_number == "+15555555555"
        assert len(OpportunityAccess.objects.filter(user=user_list.first(), opportunity=opportunity)) == 1

        user2 = User.objects.filter(username="test2")
        assert len(user2) == 1
        assert len(OpportunityAccess.objects.filter(user=user2.first(), opportunity=opportunity)) == 1

    @pytest.mark.django_db
    @pytest.mark.parametrize(
        "error",
        [
            httpx.HTTPStatusError(
                "not found",
                request=httpx.Request("GET", "https://connectid.test/users/fetch_users"),
                response=httpx.Response(404),
            ),
            httpx.HTTPStatusError(
                "unavailable",
                request=httpx.Request("GET", "https://connectid.test/users/fetch_users"),
                response=httpx.Response(503),
            ),
            httpx.ConnectError("connection refused"),
        ],
    )
    def test_add_connect_users_retries_when_connectid_unavailable(self, error):
        opportunity = OpportunityFactory()
        PaymentUnitFactory(opportunity=opportunity)
        with (
            mock.patch("commcare_connect.opportunity.tasks.fetch_users", side_effect=error),
            mock.patch.object(add_connect_users, "retry", side_effect=Retry()) as retry,
        ):
            with pytest.raises(Retry):
                add_connect_users(["+15555555555"], opportunity.id)

        retry.assert_called_once()
        assert retry.call_args.kwargs["exc"] is error
        assert UserInvite.objects.filter(opportunity=opportunity).count() == 0

    @pytest.mark.django_db
    def test_add_connect_users_raises_original_error_when_run_eagerly(self):
        opportunity = OpportunityFactory()
        PaymentUnitFactory(opportunity=opportunity)
        error = httpx.ConnectError("connection refused")
        with (
            mock.patch("commcare_connect.opportunity.tasks.fetch_users", side_effect=error),
            mock.patch.object(add_connect_users, "retry") as retry,
        ):
            with pytest.raises(httpx.ConnectError):
                add_connect_users.apply(args=(["+15555555555"], opportunity.id), throw=True)

        retry.assert_not_called()

    @pytest.mark.django_db
    def test_add_connect_users_does_not_retry_non_transient_error(self):
        opportunity = OpportunityFactory()
        PaymentUnitFactory(opportunity=opportunity)
        error = httpx.HTTPStatusError(
            "unauthorized",
            request=httpx.Request("GET", "https://connectid.test/users/fetch_users"),
            response=httpx.Response(401),
        )
        with (
            mock.patch("commcare_connect.opportunity.tasks.fetch_users", side_effect=error),
            mock.patch.object(add_connect_users, "retry") as retry,
        ):
            with pytest.raises(httpx.HTTPStatusError):
                add_connect_users(["+15555555555"], opportunity.id)

        retry.assert_not_called()

    @pytest.mark.django_db
    def test_add_connect_users_skips_opportunity_without_valid_end_date(self, unusable_end_date):
        opportunity = OpportunityFactory(end_date=unusable_end_date)
        PaymentUnitFactory(opportunity=opportunity)
        with mock.patch("commcare_connect.opportunity.tasks.fetch_users") as fetch_users:
            fetch_users.return_value = [
                ConnectIdUser(username="test", phone_number="+15555555555", name="a"),
            ]
            add_connect_users(["+15555555555"], opportunity.id)

        fetch_users.assert_not_called()
        assert User.objects.filter(username="test").count() == 0
        assert OpportunityAccess.objects.filter(opportunity=opportunity).count() == 0
        assert UserInvite.objects.filter(opportunity=opportunity).count() == 0


def test_send_inactive_notification_learn_inactive_message(mobile_user: User, opportunity: Opportunity):
    learn_modules = LearnModuleFactory.create_batch(2, app=opportunity.learn_app)
    access = OpportunityAccess.objects.get(user=mobile_user, opportunity=opportunity)
    CompletedModuleFactory.create(
        date=now() - datetime.timedelta(days=3),
        user=mobile_user,
        opportunity=opportunity,
        module=learn_modules[0],
        opportunity_access=access,
    )
    access.refresh_from_db()
    message = _get_inactive_message(access)
    assert message is not None
    assert message.usernames[0] == mobile_user.username
    assert message.data.get("title") == f"Resume your learning journey for {opportunity.name}"


def test_send_inactive_notification_deliver_inactive_message(mobile_user: User, opportunity: Opportunity):
    learn_modules = LearnModuleFactory.create_batch(2, app=opportunity.learn_app)
    access = OpportunityAccess.objects.get(user=mobile_user, opportunity=opportunity)
    for learn_module in learn_modules:
        CompletedModuleFactory.create(
            user=mobile_user,
            opportunity=opportunity,
            module=learn_module,
            date=now() - datetime.timedelta(days=2),
            opportunity_access=access,
        )
    access.refresh_from_db()
    OpportunityClaimFactory.create(opportunity_access=access, end_date=opportunity.end_date)
    UserVisitFactory.create(
        user=mobile_user,
        opportunity=opportunity,
        visit_date=now() - datetime.timedelta(days=2),
        opportunity_access=access,
    )

    message = _get_inactive_message(access)
    assert message is not None
    assert message.usernames[0] == mobile_user.username
    assert message.data.get("title") == f"Resume your job for {opportunity.name}"


@pytest.mark.parametrize("completed_count, expected_title", [(1, "Resume your learning journey for {}"), (2, None)])
def test_send_inactive_notification_not_claimed_learn_message(
    mobile_user: User, opportunity: Opportunity, completed_count, expected_title
):
    # Finishing learning no longer sends "Claim your job" from here: the claim reminder does (TestClaimReminder).
    learn_modules = LearnModuleFactory.create_batch(2, app=opportunity.learn_app)
    access = OpportunityAccess.objects.get(user=mobile_user, opportunity=opportunity)
    for learn_module in learn_modules[:completed_count]:
        CompletedModuleFactory.create(
            user=mobile_user,
            opportunity=opportunity,
            module=learn_module,
            date=now() - datetime.timedelta(days=3),
            opportunity_access=access,
        )
    access.refresh_from_db()
    message = _get_inactive_message(access)
    if expected_title is None:
        assert message is None
        return
    assert message.usernames[0] == mobile_user.username
    assert message.data.get("action") == "ccc_learn_progress"
    assert message.data.get("title") == expected_title.format(opportunity.name)


def _run_inactive_notifications():
    with mock.patch("commcare_connect.opportunity.tasks.queue_message_bulk") as queue:
        send_notification_inactive_users()
    (messages,) = queue.call_args.args
    return messages


def _claim_reminders(messages):
    return [message for message in messages if message.data.get("key") == "claim_reminder"]


def _days_ago(days):
    return now() - datetime.timedelta(days=days)


@pytest.mark.django_db
class TestClaimReminder:
    @pytest.fixture
    def learn_less_access(self, organization):
        opportunity = OpportunityFactory(organization=organization, learn_app=None)
        access = OpportunityAccessFactory(opportunity=opportunity)
        return access

    def _invited(self, access, days):
        OpportunityAccess.objects.filter(pk=access.pk).update(invited_date=_days_ago(days))

    @pytest.mark.parametrize("days, expect_reminder", [(2, False), (3, True), (6, True)])
    def test_learn_less_reminder_after_invite(self, learn_less_access, days, expect_reminder):
        self._invited(learn_less_access, days)

        reminders = _claim_reminders(_run_inactive_notifications())

        assert len(reminders) == int(expect_reminder)
        if expect_reminder:
            opportunity = learn_less_access.opportunity
            assert reminders[0].usernames == [learn_less_access.user.username]
            body = reminders[0].data.pop("body")
            assert "completed your learning" not in body
            assert reminders[0].data == {
                "action": "ccc_generic_opportunity",
                "title": f"Claim your job for {opportunity.name}",
                "opportunity_uuid": str(opportunity.opportunity_id),
                "key": "claim_reminder",
                "require_app_sync": "false",
            }

    @pytest.mark.parametrize("days, expect_reminder", [(2, False), (3, True), (6, True)])
    def test_learn_app_reminder_after_learning(self, mobile_user, opportunity, days, expect_reminder):
        access = OpportunityAccess.objects.get(user=mobile_user, opportunity=opportunity)
        self._invited(access, 30)
        OpportunityAccess.objects.filter(pk=access.pk).update(completed_learn_date=_days_ago(days))

        reminders = _claim_reminders(_run_inactive_notifications())

        assert len(reminders) == int(expect_reminder)
        if expect_reminder:
            assert "completed your learning" in reminders[0].data["body"]

    def test_learn_app_no_reminder_before_learning_is_finished(self, mobile_user, opportunity):
        access = OpportunityAccess.objects.get(user=mobile_user, opportunity=opportunity)
        self._invited(access, 30)

        assert _claim_reminders(_run_inactive_notifications()) == []

    def test_sent_at_most_once(self, learn_less_access):
        self._invited(learn_less_access, 3)

        assert len(_claim_reminders(_run_inactive_notifications())) == 1
        learn_less_access.refresh_from_db()
        assert learn_less_access.claim_reminder_sent_at is not None
        assert _claim_reminders(_run_inactive_notifications()) == []

    def test_failed_run_keeps_the_reminder_due(self, learn_less_access):
        self._invited(learn_less_access, 3)

        error = httpx.HTTPStatusError(
            "boom",
            request=httpx.Request("POST", "https://connectid.test/messaging/send_bulk/"),
            response=httpx.Response(500),
        )
        with mock.patch("commcare_connect.opportunity.tasks.queue_message_bulk", side_effect=error):
            with pytest.raises(httpx.HTTPStatusError):
                send_notification_inactive_users()

        learn_less_access.refresh_from_db()
        assert learn_less_access.claim_reminder_sent_at is None
        assert len(_claim_reminders(_run_inactive_notifications())) == 1

    def test_no_reminder_once_claimed(self, learn_less_access):
        self._invited(learn_less_access, 3)
        OpportunityClaimFactory(opportunity_access=learn_less_access, end_date=learn_less_access.opportunity.end_date)

        assert _claim_reminders(_run_inactive_notifications()) == []

    def test_backfill_skips_workers_who_already_finished_learning(self, mobile_user, opportunity, learn_less_access):
        from django.apps import apps

        migration = importlib.import_module(
            "commcare_connect.opportunity.migrations.0165_opportunityaccess_claim_reminder_sent_at"
        )
        finished = OpportunityAccess.objects.get(user=mobile_user, opportunity=opportunity)
        OpportunityAccess.objects.filter(pk=finished.pk).update(completed_learn_date=_days_ago(10))
        claimed = OpportunityAccessFactory(opportunity=opportunity, completed_learn_date=_days_ago(10))
        OpportunityClaimFactory(opportunity_access=claimed, end_date=opportunity.end_date)
        learning = OpportunityAccessFactory(opportunity=opportunity)

        migration.mark_finished_learners_as_reminded(apps, None)

        finished.refresh_from_db()
        assert finished.claim_reminder_sent_at is not None
        for untouched in (claimed, learning, learn_less_access):
            untouched.refresh_from_db()
            assert untouched.claim_reminder_sent_at is None


def test_send_inactive_notification_active_user(mobile_user: User, opportunity: Opportunity):
    learn_modules = LearnModuleFactory.create_batch(2, app=opportunity.learn_app)
    access = OpportunityAccess.objects.get(user=mobile_user, opportunity=opportunity)
    for learn_module in learn_modules:
        CompletedModuleFactory.create(
            user=mobile_user,
            opportunity=opportunity,
            module=learn_module,
            date=now() - datetime.timedelta(days=2),
            opportunity_access=access,
        )
    access = OpportunityAccess.objects.get(user=mobile_user, opportunity=opportunity)
    OpportunityClaimFactory.create(opportunity_access=access, end_date=opportunity.end_date)
    UserVisitFactory.create(
        user=mobile_user,
        opportunity=opportunity,
        visit_date=now() - datetime.timedelta(days=1),
        opportunity_access=access,
    )
    message = _get_inactive_message(access)
    assert message is None


def test_download_attachments(mobile_user: User, opportunity: Opportunity):
    learn_modules = LearnModuleFactory.create_batch(2, app=opportunity.learn_app)
    for learn_module in learn_modules:
        CompletedModuleFactory.create(
            user=mobile_user,
            opportunity=opportunity,
            module=learn_module,
            date=now() - datetime.timedelta(days=2),
        )
    access = OpportunityAccess.objects.get(user=mobile_user, opportunity=opportunity)
    OpportunityClaimFactory.create(opportunity_access=access, end_date=opportunity.end_date)
    user_visit = UserVisitFactory.create(
        user=mobile_user,
        opportunity=opportunity,
        form_json={"attachments": {"myimage.jpg": {"content_type": "image/jpeg", "length": 20}}},
    )
    with (
        mock.patch("commcare_connect.opportunity.tasks.httpx.get") as get_response,
        mock.patch("commcare_connect.opportunity.tasks.default_storage.save") as save_blob,
    ):
        get_response.return_value.content = b"asdas"
        download_user_visit_attachments.run(user_visit.id)
        blob_meta = BlobMeta.objects.first()

        assert blob_meta.name == "myimage.jpg"
        assert blob_meta.parent_id == user_visit.xform_id
        assert blob_meta.content_length == 20
        assert blob_meta.content_type == "image/jpeg"
        blob_id, content_file = save_blob.call_args_list[0].args
        assert str(blob_id) == blob_meta.blob_id
        assert content_file.read() == b"asdas"


def test_download_routes_audio_to_audio_attachment(mobile_user: User, opportunity: Opportunity):
    user_visit = UserVisitFactory.create(
        user=mobile_user,
        opportunity=opportunity,
        form_json={
            "attachments": {
                "myimage.jpg": {"content_type": "image/jpeg", "length": 20},
                "recording.m4a": {"content_type": "audio/mp4", "length": 50},
            }
        },
    )
    with (
        mock.patch("commcare_connect.opportunity.tasks.httpx.get") as get_response,
        mock.patch("commcare_connect.opportunity.tasks.default_storage.save") as save_blob,
    ):
        get_response.return_value.content = b"bytes"
        download_user_visit_attachments.run(user_visit.id)

    # Image still goes to BlobMeta
    blob_metas = BlobMeta.objects.filter(parent_id=user_visit.xform_id)
    assert blob_metas.count() == 1
    assert blob_metas.first().name == "myimage.jpg"

    # Audio goes to AudioAttachment, not BlobMeta
    assert not BlobMeta.objects.filter(name="recording.m4a").exists()
    audios = AudioAttachment.objects.filter(user_visit=user_visit)
    assert audios.count() == 1
    audio = audios.first()
    assert audio.name == "recording.m4a"
    assert audio.content_type == "audio/mp4"
    assert audio.content_length == 50
    # Bytes saved under the audio's blob_id
    saved_keys = [call.args[0] for call in save_blob.call_args_list]
    assert str(audio.blob_id) in saved_keys


def test_download_audio_attachment_is_idempotent(mobile_user: User, opportunity: Opportunity):
    user_visit = UserVisitFactory.create(
        user=mobile_user,
        opportunity=opportunity,
        form_json={"attachments": {"recording.m4a": {"content_type": "audio/mp4", "length": 50}}},
    )
    with (
        mock.patch("commcare_connect.opportunity.tasks.httpx.get") as get_response,
        mock.patch("commcare_connect.opportunity.tasks.default_storage.save") as save_blob,
    ):
        get_response.return_value.content = b"bytes"
        download_user_visit_attachments.run(user_visit.id)
        download_user_visit_attachments.run(user_visit.id)

    assert AudioAttachment.objects.filter(user_visit=user_visit).count() == 1
    assert save_blob.call_count == 1


@pytest.mark.django_db
def test_download_inaccessibility_request_attachments_creates_blobs(opportunity):
    xform_id = str(uuid.uuid4())
    WorkAreaInaccessibilityRequestFactory(
        xform_id=xform_id,
        work_area__opportunity=opportunity,
    )
    attachments = {
        "form.xml": {"content_type": "text/xml", "length": 500},
        "photo.jpg": {"content_type": "image/jpeg", "length": 20},
    }

    with (
        mock.patch("commcare_connect.opportunity.tasks.httpx.get") as get_response,
        mock.patch("commcare_connect.opportunity.tasks.default_storage.save") as save_blob,
    ):
        get_response.return_value.content = b"imgdata"
        download_inaccessibility_request_attachments.run(xform_id, attachments)

    assert BlobMeta.objects.filter(parent_id=xform_id).count() == 1  # form.xml excluded
    blob = BlobMeta.objects.get(parent_id=xform_id)
    assert blob.name == "photo.jpg"
    assert blob.content_length == 20
    assert blob.content_type == "image/jpeg"
    blob_id, content_file = save_blob.call_args_list[0].args
    assert str(blob_id) == blob.blob_id
    assert content_file.read() == b"imgdata"


@pytest.mark.django_db
def test_download_inaccessibility_request_attachments_skips_existing_blobs(opportunity):
    xform_id = str(uuid.uuid4())
    WorkAreaInaccessibilityRequestFactory(
        xform_id=xform_id,
        work_area__opportunity=opportunity,
    )
    BlobMeta.objects.create(
        name="photo.jpg",
        parent_id=xform_id,
        content_length=20,
        content_type="image/jpeg",
    )
    attachments = {"photo.jpg": {"content_type": "image/jpeg", "length": 20}}

    with (
        mock.patch("commcare_connect.opportunity.tasks.httpx.get") as get_response,
        mock.patch("commcare_connect.opportunity.tasks.default_storage.save") as save_blob,
    ):
        download_inaccessibility_request_attachments.run(xform_id, attachments)

    get_response.assert_not_called()
    save_blob.assert_not_called()


@pytest.mark.django_db
class TestGenerateAutomatedServiceDeliveryInvoice:
    @pytest.fixture(autouse=True)
    def setup_mocks(self):
        with (
            mock.patch("commcare_connect.opportunity.tasks.get_start_date_for_invoice") as mock_start_date,
            mock.patch("commcare_connect.opportunity.tasks.get_end_date_previous_month") as mock_end_date,
            mock.patch("commcare_connect.opportunity.tasks.generate_invoice_number") as mock_invoice_number,
            mock.patch(
                "commcare_connect.opportunity.tasks.OPPORTUNITY_AUTO_INVOICE_START_DATE",
                datetime.date(2020, 1, 1),
            ),
            mock.patch(
                "commcare_connect.opportunity.models.ExchangeRate.latest_exchange_rate",
                create=True,
            ) as mock_latest_exchange_rate,
        ):
            mock_start_date.return_value = datetime.date(2024, 1, 1)
            mock_end_date.return_value = datetime.date(2024, 1, 31)
            mock_invoice_number.side_effect = ["INV001", "INV002", "INV003", "INV004", "INV005"]

            rate = ExchangeRate.objects.create(
                currency_code="USD", rate=Decimal("1.00"), rate_date=datetime.date(2024, 1, 31)
            )
            mock_latest_exchange_rate.return_value = rate

            self.mock_start_date = mock_start_date
            self.mock_end_date = mock_end_date
            self.mock_invoice_number = mock_invoice_number

            yield

    def test_generate_invoice_for_two_active_opportunities(self):
        # The task saves invoices without choosing an entity, so they go to whichever entity is the default.
        BilledEntity.objects.update(is_default=False)
        bill_to = BilledEntityFactory(name="Dimagi South Africa", is_default=True)
        opportunity1 = OpportunityFactory(active=True, is_test=False, start_date=datetime.date(2026, 1, 1))
        opportunity2 = OpportunityFactory(active=True, is_test=False, start_date=datetime.date(2026, 12, 1))

        payment_unit1 = PaymentUnitFactory(opportunity=opportunity1, amount=Decimal("100.00"), org_amount=0)
        payment_unit2 = PaymentUnitFactory(opportunity=opportunity2, amount=Decimal("50.00"), org_amount=0)

        access1 = OpportunityAccessFactory(opportunity=opportunity1)
        access2 = OpportunityAccessFactory(opportunity=opportunity2)

        completed_work1 = CompletedWorkFactory(
            opportunity_access=access1,
            payment_unit=payment_unit1,
            status=CompletedWorkStatus.approved,
            status_modified_date=datetime.date(2024, 1, 4),
            saved_approved_count=1,
            invoiced_approved_count=0,
        )
        completed_work2 = CompletedWorkFactory(
            opportunity_access=access2,
            payment_unit=payment_unit2,
            status=CompletedWorkStatus.approved,
            status_modified_date=datetime.date(2024, 1, 5),
            saved_approved_count=1,
            invoiced_approved_count=0,
        )

        generate_automated_service_delivery_invoice()

        invoices = PaymentInvoice.objects.all()
        assert invoices.count() == 2
        assert {invoice.bill_to for invoice in invoices} == {bill_to}

        completed_work1.refresh_from_db()
        completed_work2.refresh_from_db()

        invoice1 = PaymentInvoice.objects.get(opportunity=opportunity1)
        assert invoice1.amount == Decimal("100.00")
        assert invoice1.status == InvoiceStatus.PENDING_NM_REVIEW
        assert invoice1.start_date == datetime.date(2024, 1, 1)
        assert invoice1.end_date == datetime.date(2024, 1, 31)
        assert completed_work1.invoiced_approved_count == 1
        assert invoice1.work_items.get().completed_work_id == completed_work1.id
        assert invoice1.work_items.get().billed_count == 1

        invoice2 = PaymentInvoice.objects.get(opportunity=opportunity2)
        assert invoice2.amount == Decimal("50.00")
        assert invoice2.status == InvoiceStatus.PENDING_NM_REVIEW
        assert invoice2.start_date == datetime.date(2024, 1, 1)
        assert invoice2.end_date == datetime.date(2024, 1, 31)
        assert {invoice1.invoice_number, invoice2.invoice_number} == {"INV001", "INV002"}
        assert completed_work2.invoiced_approved_count == 1
        assert invoice2.work_items.get().completed_work_id == completed_work2.id
        assert invoice2.work_items.get().billed_count == 1

    def test_one_failing_opportunity_does_not_abort_the_run(self):
        failing = OpportunityFactory(active=True, is_test=False, start_date=datetime.date(2026, 1, 1))
        billable = OpportunityFactory(active=True, is_test=False, start_date=datetime.date(2026, 1, 1))
        payment_unit = PaymentUnitFactory(opportunity=billable, amount=Decimal("100.00"), org_amount=0)
        access = OpportunityAccessFactory(opportunity=billable)
        CompletedWorkFactory(
            opportunity_access=access,
            payment_unit=payment_unit,
            status=CompletedWorkStatus.approved,
            status_modified_date=datetime.date(2024, 1, 4),
            saved_approved_count=1,
            invoiced_approved_count=0,
        )

        def start_date(opportunity):
            if opportunity.id == failing.id:
                raise Exception("no exchange rate for the billed month")
            return datetime.date(2024, 1, 1)

        self.mock_start_date.side_effect = start_date

        with mock.patch("commcare_connect.opportunity.tasks._send_auto_invoice_created_notification") as mock_notify:
            generate_automated_service_delivery_invoice()

        assert not PaymentInvoice.objects.filter(opportunity=failing).exists()
        invoice = PaymentInvoice.objects.get(opportunity=billable)
        # The notification still fires, or the invoices that did get billed go unannounced.
        mock_notify.assert_called_once_with([invoice.id])

    @pytest.mark.parametrize(
        "active, is_test, start_date",
        [
            (False, False, datetime.date(2026, 1, 1)),
            (True, True, datetime.date(2026, 1, 1)),
            (True, False, datetime.date(2025, 12, 31)),
        ],
        ids=["inactive", "test_opportunity", "starts_before_the_cutoff"],
    )
    def test_no_invoice_for_ineligible_opportunity(self, active, is_test, start_date):
        opportunity = OpportunityFactory(active=active, is_test=is_test, start_date=start_date)
        payment_unit = PaymentUnitFactory(opportunity=opportunity, amount=Decimal("100.00"))
        access = OpportunityAccessFactory(opportunity=opportunity)
        completed_work = CompletedWorkFactory(
            opportunity_access=access,
            payment_unit=payment_unit,
            status=CompletedWorkStatus.approved,
            status_modified_date=datetime.date(2024, 1, 5),
            saved_approved_count=1,
            invoiced_approved_count=0,
        )

        cutoff = datetime.date(2026, 1, 1)
        with mock.patch("commcare_connect.opportunity.tasks.OPPORTUNITY_AUTO_INVOICE_START_DATE", cutoff):
            generate_automated_service_delivery_invoice()

        completed_work.refresh_from_db()

        assert PaymentInvoice.objects.count() == 0
        assert completed_work.invoiced_approved_count == 0
        assert not CompletedWorkInvoice.objects.exists()

    def test_no_invoice_with_no_approved_work(self):
        opportunity = OpportunityFactory(active=True, is_test=False, start_date=datetime.date(2026, 1, 1))

        generate_automated_service_delivery_invoice()

        invoice = PaymentInvoice.objects.filter(opportunity=opportunity)
        assert len(invoice) == 0

    def test_late_delta_bills_on_the_next_automated_invoice(self):
        opportunity = OpportunityFactory(active=True, is_test=False, start_date=datetime.date(2023, 1, 1))
        payment_unit = PaymentUnitFactory(opportunity=opportunity, amount=Decimal("100.00"), org_amount=0)
        access = OpportunityAccessFactory(opportunity=opportunity)
        work = CompletedWorkFactory(
            opportunity_access=access,
            payment_unit=payment_unit,
            status=CompletedWorkStatus.approved,
            status_modified_date=datetime.date(2023, 11, 15),
            saved_approved_count=1,
            invoiced_approved_count=1,
        )
        # November was already billed, so the first-billing snapshot prevents the next
        # unit from being treated as a first billing and backdating to November.
        earlier_invoice = CompletedWorkInvoiceFactory(
            invoice__opportunity=opportunity,
            completed_work=work,
            billed_count=1,
            month=datetime.date(2023, 11, 1),
            is_delta=False,
        ).invoice
        new_invoices = PaymentInvoice.objects.exclude(pk=earlier_invoice.pk)

        generate_automated_service_delivery_invoice()
        assert not new_invoices.exists()  # fully billed: no empty invoice is left behind

        work.saved_approved_count = 2
        work.save(update_fields=["saved_approved_count"])

        generate_automated_service_delivery_invoice()

        invoice = new_invoices.get(opportunity=opportunity)
        row = invoice.work_items.get()
        assert row.billed_count == 1
        assert row.month == datetime.date(2024, 1, 1)  # the billing month, not November 2023
        assert row.is_delta is True
        assert invoice.start_date == datetime.date(2024, 1, 1)  # the window start, which is the billed month
        assert invoice.end_date == datetime.date(2024, 1, 31)
        assert invoice.amount == Decimal("100.00")
        work.refresh_from_db()
        assert work.invoiced_approved_count == 2


@pytest.mark.django_db
class TestAutoDeactivateEndedOpportunities:
    def test_deactivates_opportunities_30_days_after_end(self):
        cutoff = datetime.date.today() - datetime.timedelta(days=30)
        opp_to_deactivate = OpportunityFactory(active=True, end_date=cutoff)
        opp_still_active = OpportunityFactory(active=True, end_date=datetime.date.today())
        opp_already_inactive = OpportunityFactory(active=False, end_date=cutoff)

        auto_deactivate_ended_opportunities()

        opp_to_deactivate.refresh_from_db()
        opp_still_active.refresh_from_db()
        opp_already_inactive.refresh_from_db()

        assert opp_to_deactivate.active is False
        assert opp_still_active.active is True
        assert opp_already_inactive.active is False  # unchanged

    def test_records_pghistory_event_with_system_context(self):
        cutoff = datetime.date.today() - datetime.timedelta(days=30)
        opp = OpportunityFactory(active=True, end_date=cutoff)

        auto_deactivate_ended_opportunities()

        # Should have 2 events: initial create + the deactivation
        events = OpportunityActiveEvent.objects.filter(pgh_obj=opp).order_by("pgh_id")
        assert events.count() == 1
        deactivation_event = events.last()
        assert deactivation_event.active is False
        assert deactivation_event.pgh_context is not None
        assert deactivation_event.pgh_context.metadata["username"] == "system"
        assert (
            deactivation_event.pgh_context.metadata["action"]
            == "commcare_connect.opportunity.tasks.auto_deactivate_ended_opportunities"
        )


@pytest.mark.django_db
class TestAutoArchiveTestOpportunities:
    @pytest.mark.parametrize(
        "is_test,days_ago,expected_archived",
        [
            (True, OPPORTUNITY_AUTO_ARCHIVE_DAYS, True),
            (True, OPPORTUNITY_AUTO_ARCHIVE_DAYS - 1, False),
            (False, OPPORTUNITY_AUTO_ARCHIVE_DAYS, False),
        ],
    )
    def test_archive_boundary_conditions(self, is_test, days_ago, expected_archived):
        end_date = datetime.date.today() - datetime.timedelta(days=days_ago)
        opp = OpportunityFactory(is_test=is_test, archived=False, end_date=end_date)
        auto_archive_test_opportunities()
        opp.refresh_from_db()
        assert opp.archived is expected_archived


@mock.patch("commcare_connect.opportunity.tasks.send_message")
def test_notify_user_for_scored_assessment(send_message_patch):
    assessment = AssessmentFactory()
    notify_user_for_scored_assessment(assessment.pk)
    assert send_message_patch.call_count == 1
    send_message_patch.assert_called_with(
        Message(
            usernames=[assessment.user.username],
            data={
                "action": "ccc_generic_opportunity",
                "key": "scored_assessment",
                "opportunity_status": "learn",
                "opportunity_id": str(assessment.opportunity.id),
                "opportunity_uuid": str(assessment.opportunity.opportunity_id),
                "title": "Update on your Assessment",
                "body": f"Assessment for opportunity '{assessment.opportunity.name}' scored, check your status",
            },
        )
    )


def test_save_export_uses_export_storage():
    mock_storage_cls = mock.MagicMock()
    mock_storage_cls.return_value.save.side_effect = lambda name, content: name
    dataset = Dataset(["val1", "val2"], headers=["col1", "col2"])
    filename = "2026-03-09T10:00:00_test_visit_export.csv"

    with mock.patch.dict(
        "sys.modules", {"commcare_connect.utils.storages": mock.MagicMock(ExportS3Boto3Storage=mock_storage_cls)}
    ):
        result = save_export(dataset, filename, "csv")

    mock_storage_cls.return_value.save.assert_called_once()
    assert result == filename


@pytest.mark.django_db
class TestExportTasksCreateExportFile:
    @mock.patch("commcare_connect.opportunity.tasks.save_export_file")
    @mock.patch("commcare_connect.opportunity.tasks.build_invoice_pdf_zip")
    def test_generate_invoice_pdf_zip_export(self, mock_build, mock_save, opportunity):
        mine = PaymentInvoiceFactory(opportunity=opportunity)
        other = PaymentInvoiceFactory()
        mock_build.return_value = b"zip"
        generate_invoice_pdf_zip_export(opportunity.id, [mine.id, other.id])
        assert list(mock_build.call_args[0][0]) == [mine]
        args = mock_save.call_args[0]
        assert args[0].endswith("_invoice_pdfs.zip")
        assert args[1] == b"zip"

    @mock.patch("commcare_connect.opportunity.tasks.save_export")
    @mock.patch("commcare_connect.opportunity.tasks.build_invoice_summary_dataset")
    def test_generate_invoice_summary_export(self, mock_build, mock_save, opportunity):
        invoice = PaymentInvoiceFactory(opportunity=opportunity)
        mock_build.return_value = Dataset()
        generate_invoice_summary_export(opportunity.id, [invoice.id])
        assert list(mock_build.call_args[0][0]) == [invoice]
        args = mock_save.call_args[0]
        assert args[1].endswith("_invoice_summary.csv")
        assert args[2] == "csv"

    @mock.patch("commcare_connect.opportunity.tasks.save_export")
    @mock.patch("commcare_connect.opportunity.tasks.UserVisitExporter")
    def test_generate_visit_export(self, mock_exporter_cls, mock_save, opportunity):
        mock_exporter_cls.return_value.get_dataset.return_value = Dataset()
        generate_visit_export(opportunity.id, None, None, [], "csv", False)
        mock_save.assert_called_once()
        args = mock_save.call_args[0]
        assert args[1].endswith("_visit_export.csv")
        assert args[2] == "csv"

    @pytest.mark.parametrize(
        "export_task, builder, extra_args, filename_suffix",
        [
            (generate_review_visit_export, "export_user_visit_review_data", (None, None, []), "_review_visit_export"),
            (generate_payment_export, "export_empty_payment_table", (), "_payment_export"),
            (generate_user_status_export, "export_user_status_table", (), "_user_status"),
            (generate_deliver_status_export, "export_deliver_status_table", (), "_deliver_status"),
        ],
        ids=["review_visit", "payment", "user_status", "deliver_status"],
    )
    @mock.patch("commcare_connect.opportunity.tasks.save_export")
    def test_generate_table_export(self, mock_save, opportunity, export_task, builder, extra_args, filename_suffix):
        with mock.patch(f"commcare_connect.opportunity.tasks.{builder}", return_value=Dataset()):
            export_task(opportunity.id, *extra_args, "csv")
        mock_save.assert_called_once()
        args = mock_save.call_args[0]
        assert args[1].endswith(f"{filename_suffix}.csv")
        assert args[2] == "csv"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "send_notification, title, body, key, send_push",
    [
        (
            send_task_assignment_notification,
            "New Task Assigned",
            "A task has been assigned to you. You must complete it before continuing Delivery activities.",
            "task_assignment",
            True,
        ),
        (
            send_task_completion_notification,
            "Task Completed",
            "You have completed the task '{task_name}'.",
            "task_completion",
            False,
        ),
    ],
    ids=["assignment", "completion"],
)
@mock.patch("commcare_connect.opportunity.tasks.send_message")
def test_send_task_notification(send_message_patch, send_notification, title, body, key, send_push):
    opportunity = OpportunityFactory()
    access = OpportunityAccessFactory(opportunity=opportunity)
    task_type = TaskTypeFactory(app=opportunity.deliver_app)
    assigned_task = AssignedTaskFactory(opportunity_access=access, task_type=task_type)

    send_notification(assigned_task.pk)

    assert send_message_patch.call_count == 1
    send_message_patch.assert_called_with(
        Message(
            usernames=[access.user.username],
            data={
                "action": "ccc_generic_opportunity",
                "title": title,
                "body": body.format(task_name=task_type.name),
                "opportunity_uuid": str(opportunity.opportunity_id),
                "opportunity_status": "delivery",
                "key": key,
                "session_endpoint_id": "cc_app_home",
            },
            send_push=send_push,
        )
    )


@pytest.mark.parametrize(
    ("seen_users", "expect_error", "expect_text"),
    [
        ({"a"}, False, "uploaded successfully for 1 user."),
        ({"a", "b"}, False, "uploaded successfully for 2 users."),
        (set(), True, "No payments were uploaded."),
    ],
)
def test_get_payment_import_result_message(seen_users, expect_error, expect_text):
    from commcare_connect.opportunity.tasks import get_payment_import_result_message
    from commcare_connect.opportunity.visit_import import PaymentImportStatus

    status = PaymentImportStatus(seen_users=seen_users)
    message, is_error = get_payment_import_result_message(status)

    assert is_error is expect_error
    assert expect_text in message


@pytest.mark.django_db
def test_send_payment_notification_queues_bulk_message():
    payment = PaymentFactory()
    access = payment.opportunity_access

    with mock.patch("commcare_connect.opportunity.tasks.queue_message_bulk") as queue:
        send_payment_notification(access.opportunity_id, [payment.id])

    queue.assert_called_once()
    (messages,) = queue.call_args.args
    assert [message.usernames for message in messages] == [[access.user.username]]
    assert messages[0].data["payment_uuid"] == str(payment.payment_id)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("content", "failure", "is_error", "expected"),
    [
        (b"visit id,status,rejected reason\nunknown-visit,approved,\n", None, False, "Visit status import complete."),
        # Rows of different lengths, such as a script uploaded by mistake.
        (b"visit id,status\na,b,c\n", None, True, "The file could not be read"),
        # The detail of an unexpected error stays in the log, out of the message org members read.
        (
            b"visit id,status,rejected reason\n",
            RuntimeError("boom"),
            True,
            "Unexpected error during visit status import",
        ),
    ],
)
def test_bulk_update_visit_status_task_result(opportunity, content, failure, is_error, expected):
    file_path = default_storage.save("visit_import_test", ContentFile(content))

    with (
        mock.patch("commcare_connect.opportunity.tasks.set_task_progress") as set_progress,
        mock.patch(
            "commcare_connect.opportunity.visit_import.bulk_update_visit_status",
            side_effect=failure,
            wraps=bulk_update_visit_status,
        ),
    ):
        bulk_update_visit_status_task.apply(args=(opportunity.id, file_path, "csv"), throw=True)

    assert not default_storage.exists(file_path), "the upload is deleted whatever the outcome"
    message = set_progress.call_args.args[1]
    assert set_progress.call_args.kwargs == {"is_complete": True, "is_error": is_error}
    assert expected in message
    assert "boom" not in message


@pytest.mark.django_db
def test_sync_skips_learn_half_without_learn_app(opportunity, monkeypatch):
    opportunity.learn_app = None
    opportunity.save()

    def no_learn_app_fetch(app):
        raise AssertionError("fetched a Learn app the opportunity doesn't have")

    monkeypatch.setattr("commcare_connect.opportunity.tasks.get_connect_blocks_for_app", no_learn_app_fetch)
    monkeypatch.setattr(
        "commcare_connect.opportunity.tasks.get_deliver_units_for_app",
        lambda app: [AppDeliverUnit(id="du1", name="Unit 1")],
    )

    sync_learn_modules_and_deliver_units(opportunity)

    assert list(DeliverUnit.objects.filter(app=opportunity.deliver_app).values_list("slug", flat=True)) == ["du1"]
