import datetime
import logging
from decimal import Decimal

import httpx
import pghistory
import sentry_sdk
from allauth.utils import build_absolute_uri
from dateutil.relativedelta import relativedelta
from django.conf import settings
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.text import slugify
from django.utils.timezone import localdate, now
from django.utils.translation import gettext, ngettext
from tablib import Dataset

from commcare_connect.cache import quickcache
from commcare_connect.connect_id_client import fetch_users, queue_message_bulk, send_message
from commcare_connect.connect_id_client.models import ConnectIdUser, Message
from commcare_connect.jira_service_desk import JiraServiceDeskNotConfigured, attach_temporary_file, create_request
from commcare_connect.microplanning.models import WorkAreaInaccessibilityRequest
from commcare_connect.opportunity.app_xml import get_connect_blocks_for_app, get_deliver_units_for_app
from commcare_connect.opportunity.deletion import delete_opportunity
from commcare_connect.opportunity.export import (
    UserVisitExporter,
    export_deliver_status_table,
    export_empty_payment_table,
    export_user_status_table,
    export_user_visit_review_data,
)
from commcare_connect.opportunity.models import (
    Assessment,
    AssignedTask,
    AudioAttachment,
    BlobMeta,
    CompletedWorkStatus,
    DeliverUnit,
    ExchangeRate,
    InvoiceFinanceRequest,
    InvoiceFinanceRequestStatus,
    InvoiceStatus,
    LearnModule,
    Opportunity,
    OpportunityAccess,
    OpportunityClaim,
    Payment,
    PaymentInvoice,
    UserInvite,
    UserInviteStatus,
    UserVisit,
    VisitReviewStatus,
    VisitValidationStatus,
)
from commcare_connect.opportunity.utils import finance_request as finance_request_utils
from commcare_connect.opportunity.utils.completed_work import update_status
from commcare_connect.opportunity.utils.invoice import generate_invoice_number, get_start_date_for_invoice
from commcare_connect.opportunity.utils.invoice_export import (
    build_invoice_pdf_zip,
    build_invoice_summary_dataset,
    invoice_pdf_filename,
    render_invoice_pdf,
)
from commcare_connect.opportunity.utils.invoice_line_items import bill_invoice
from commcare_connect.users.models import User
from commcare_connect.users.user_credentials import UserCredentialIssuer
from commcare_connect.utils.analytics import Event, GATrackingInfo, _serialize_events, send_event_task
from commcare_connect.utils.celery import get_export_storage, set_task_progress
from commcare_connect.utils.datetime import get_end_date_previous_month, is_date_before
from commcare_connect.utils.sms import send_sms
from config import celery_app

logger = logging.getLogger(__name__)

OPPORTUNITY_AUTO_DEACTIVATION_DAYS = 30
OPPORTUNITY_AUTO_ARCHIVE_DAYS = 30
OPPORTUNITY_AUTO_INVOICE_START_DATE = datetime.date(2026, 1, 1)
SYSTEM = "system"


def sync_learn_modules_and_deliver_units(opportunity):
    """Fetch learn modules and deliver units from CommCare HQ and upsert them for the opportunity's apps."""
    learn_app = opportunity.learn_app
    deliver_app = opportunity.deliver_app
    # Learn-less opportunities have no Learn app to read modules from.
    learn_app_connect_blocks = get_connect_blocks_for_app(learn_app) if learn_app else []
    deliver_app_connect_blocks = get_deliver_units_for_app(deliver_app)

    for block in learn_app_connect_blocks:
        LearnModule.objects.update_or_create(
            app=learn_app,
            slug=block.id,
            defaults={
                "name": block.name,
                "description": block.description,
                "time_estimate": block.time_estimate,
                "time_estimate_minutes": block.time_estimate_minutes,
            },
        )

    for block in deliver_app_connect_blocks:
        DeliverUnit.objects.get_or_create_for_opportunity(opportunity, block.id, defaults={"name": block.name})


@celery_app.task()
def create_learn_modules_and_deliver_units(opportunity_id):
    opportunity = Opportunity.objects.get(id=opportunity_id)
    sync_learn_modules_and_deliver_units(opportunity)


# ConnectID answers 404 for every path while kamal-proxy has no healthy container (e.g. a failed deploy),
# so on /users/fetch_users, which always exists, a 404 means ConnectID is unavailable, not that a resource is missing.
CONNECTID_TRANSIENT_STATUS_CODES = frozenset({404, 502, 503, 504})
ADD_CONNECT_USERS_MAX_RETRIES = 5
ADD_CONNECT_USERS_RETRY_BASE_SECONDS = 30
ADD_CONNECT_USERS_RETRY_MAX_SECONDS = 300


def _is_transient_connectid_error(exc: Exception) -> bool:
    if isinstance(exc, httpx.TransportError):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in CONNECTID_TRANSIENT_STATUS_CODES
    return False


def _fetch_users_or_retry(task, user_list: list[str], opportunity_id) -> list[ConnectIdUser]:
    """Fetch users from ConnectID, retrying ``task`` while ConnectID is unavailable.

    Nothing has been written when this runs, so a retry is safe. Once retries run out, ``task.retry``
    re-raises the original error and Sentry reports it as before. Other errors are raised straight away.
    """
    try:
        return fetch_users(user_list)
    except httpx.HTTPError as exc:
        if not _is_transient_connectid_error(exc):
            raise
        logger.warning(
            "ConnectID unavailable while inviting %d users to opportunity %s (attempt %d): %s",
            len(user_list),
            opportunity_id,
            task.request.retries + 1,
            exc,
        )
        # A task run inline (CELERY_TASK_ALWAYS_EAGER) can't wait out a retry countdown; it would only raise
        # Celery's Retry into the request that queued it, so raise the original error instead.
        if task.request.is_eager:
            raise
        countdown = min(
            ADD_CONNECT_USERS_RETRY_MAX_SECONDS, ADD_CONNECT_USERS_RETRY_BASE_SECONDS * 2**task.request.retries
        )
        raise task.retry(exc=exc, countdown=countdown)


@celery_app.task(bind=True, max_retries=ADD_CONNECT_USERS_MAX_RETRIES)
def add_connect_users(self, user_list: list[str], opportunity_id: str):
    opportunity = Opportunity.objects.get(pk=opportunity_id)
    if opportunity.has_ended:
        logger.warning("Skipping invite for ended opportunity %s (%d users)", opportunity_id, len(user_list))
        return
    if not opportunity.is_setup_complete:
        logger.warning(
            "Skipping invite for opportunity %s with incomplete setup (%d users)", opportunity_id, len(user_list)
        )
        return
    found_users = _fetch_users_or_retry(self, user_list, opportunity_id)
    not_found_users = set(user_list) - {user.phone_number for user in found_users}
    for u in not_found_users:
        UserInvite.objects.get_or_create(
            opportunity_id=opportunity_id,
            phone_number=u,
            status=UserInviteStatus.not_found,
        )
    for user in found_users:
        update_user_and_send_invite(user, opportunity_id)


def update_user_and_send_invite(user: ConnectIdUser, opp_id):
    u, _ = User.objects.update_or_create(
        username=user.username, defaults={"phone_number": user.phone_number, "name": user.name}
    )
    opportunity_access, _ = OpportunityAccess.objects.get_or_create(user=u, opportunity_id=opp_id)
    UserInvite.objects.update_or_create(
        opportunity_id=opp_id,
        phone_number=user.phone_number,
        defaults={"opportunity_access": opportunity_access},
    )
    invite_user.delay(u.pk, opportunity_access.pk)


@celery_app.task()
def invite_user(user_id, opportunity_access_id):
    user = User.objects.get(pk=user_id)
    opportunity_access = OpportunityAccess.objects.get(pk=opportunity_access_id)
    location = reverse("users:invite_redirect", args=(opportunity_access.opportunity.opportunity_id,))
    url = build_absolute_uri(None, location)
    body = f"You have been invited to a job in Connect. Click the link to accept {url}"
    if not user.phone_number:
        return
    sms_status = send_sms(user.phone_number, body)
    UserInvite.objects.update_or_create(
        opportunity_access=opportunity_access,
        defaults={
            "message_sid": sms_status.sid,
            "status": UserInviteStatus.accepted if opportunity_access.accepted else UserInviteStatus.invited,
        },
    )


@celery_app.task()
def delete_stale_opportunities():
    cutoff = now() - relativedelta(months=6)
    visit_exists = UserVisit.objects.filter(opportunity=OuterRef("pk"))
    stale_opportunities = (
        Opportunity.objects.filter(date_created__lt=cutoff)
        .annotate(has_visits=Exists(visit_exists))
        .filter(has_visits=False)
        .order_by("id")
    )
    count = 0
    for opportunity in stale_opportunities:
        logger.info(
            "Deleting stale opportunity %s (%s) created on %s",
            opportunity.id,
            opportunity.name,
            opportunity.date_created,
        )
        deleted = delete_opportunity(opportunity)
        if deleted:
            count += 1
    logger.info("Deleted %s stale opportunities created before %s", count, cutoff)


@celery_app.task()
def generate_visit_export(
    opportunity_id: int, from_date, to_date, status: list[str], export_format: str, flatten: bool
):
    opportunity = Opportunity.objects.get(id=opportunity_id)
    logger.info(
        f"Export for {opportunity.name} with date range from {from_date} to {to_date} and status {','.join(status)}"
    )
    exporter = UserVisitExporter(opportunity, flatten)
    dataset = exporter.get_dataset(from_date, to_date, [VisitValidationStatus(s) for s in status])
    export_tmp_name = f"{now().isoformat()}_{slugify(opportunity.name)}_visit_export.{export_format}"
    return save_export(dataset, export_tmp_name, export_format)


@celery_app.task()
def generate_review_visit_export(opportunity_id: int, from_date, to_date, status: list[str], export_format: str):
    opportunity = Opportunity.objects.get(id=opportunity_id)
    logger.info(
        f"""Export review visit for {opportunity.name} with date
        from {from_date} to {to_date} and status {",".join(status)}"""
    )
    dataset = export_user_visit_review_data(opportunity, from_date, to_date, [VisitReviewStatus(s) for s in status])
    export_tmp_name = f"{now().isoformat()}_{slugify(opportunity.name)}_review_visit_export.{export_format}"
    return save_export(dataset, export_tmp_name, export_format)


@celery_app.task()
def generate_payment_export(opportunity_id: int, export_format: str):
    opportunity = Opportunity.objects.get(id=opportunity_id)
    dataset = export_empty_payment_table(opportunity)
    export_tmp_name = f"{now().isoformat()}_{slugify(opportunity.name)}_payment_export.{export_format}"
    return save_export(dataset, export_tmp_name, export_format)


@celery_app.task()
def generate_user_status_export(opportunity_id: int, export_format: str):
    opportunity = Opportunity.objects.get(id=opportunity_id)
    dataset = export_user_status_table(opportunity)
    export_tmp_name = f"{now().isoformat()}_{slugify(opportunity.name)}_user_status.{export_format}"
    return save_export(dataset, export_tmp_name, export_format)


@celery_app.task()
def generate_deliver_status_export(opportunity_id: int, export_format: str):
    opportunity = Opportunity.objects.get(id=opportunity_id)
    dataset = export_deliver_status_table(opportunity)
    export_tmp_name = f"{now().isoformat()}_{slugify(opportunity.name)}_deliver_status.{export_format}"
    return save_export(dataset, export_tmp_name, export_format)


@celery_app.task(bind=True)
def generate_invoice_pdf_zip_export(self, opportunity_id: int, invoice_ids: list[int]):
    opportunity = Opportunity.objects.get(id=opportunity_id)
    invoices = _invoices_for_export(opportunity, invoice_ids)

    def report_progress(done, total):
        set_task_progress(self, gettext("Rendered %(done)s of %(total)s invoices.") % {"done": done, "total": total})

    content = build_invoice_pdf_zip(invoices, on_progress=report_progress)
    export_tmp_name = f"{now().isoformat()}_{slugify(opportunity.name)}_invoice_pdfs.zip"
    return save_export_file(export_tmp_name, content)


@celery_app.task()
def generate_invoice_summary_export(opportunity_id: int, invoice_ids: list[int]):
    opportunity = Opportunity.objects.get(id=opportunity_id)
    dataset = build_invoice_summary_dataset(_invoices_for_export(opportunity, invoice_ids))
    export_tmp_name = f"{now().isoformat()}_{slugify(opportunity.name)}_invoice_summary.csv"
    return save_export(dataset, export_tmp_name, "csv")


FINANCE_REQUEST_MAX_RETRIES = 3


@celery_app.task(bind=True, max_retries=FINANCE_REQUEST_MAX_RETRIES)
def submit_invoice_finance_request(self, finance_request_id: int):
    """Raise the Finance payment request for an invoice on the Jira service desk and link it from the invoice."""
    finance_request = InvoiceFinanceRequest.objects.select_related(
        "invoice__opportunity__organization", "invoice__exchange_rate", "invoice__payment", "submitted_by"
    ).get(id=finance_request_id)
    if finance_request.status != InvoiceFinanceRequestStatus.PENDING:
        return
    invoice = finance_request.invoice

    try:
        request_fields = finance_request_utils.build_request_fields(finance_request)
        attachment_id = attach_temporary_file(
            finance_request_utils.SERVICE_DESK_ID,
            invoice_pdf_filename(invoice),
            render_invoice_pdf(invoice),
            "application/pdf",
        )
        form_answers = finance_request_utils.build_form_answers(finance_request, attachment_id)
    except JiraServiceDeskNotConfigured:
        logger.info("Jira service desk is not configured; finance request %s not submitted", finance_request_id)
        _fail_finance_request(finance_request, gettext("Submitting to Finance is not configured."))
        return
    except httpx.HTTPError as exc:
        _retry_or_fail_finance_request(self, finance_request, exc, safe_to_resend=True)
        return
    except Exception:
        # Anything else would leave the request pending, and the invoice page polling it, forever.
        logger.exception("Finance request %s failed before reaching Jira", finance_request_id)
        _fail_finance_request(finance_request, gettext("The request could not be prepared. Try again later."))
        return

    _create_jira_request(self, finance_request, request_fields, form_answers)


def _create_jira_request(task, finance_request, request_fields: dict, form_answers: dict):
    """Create the Jira request while holding the invoice lock, the one the view takes to resend a request.

    The lock keeps a task that was delayed past the stuck-request timeout from raising a second ticket
    alongside the resend's. The request and invoice are read under it, since either may have changed while
    this task prepared the PDF.
    """
    with transaction.atomic():
        invoice = PaymentInvoice.objects.select_for_update().get(pk=finance_request.invoice_id)
        finance_request.refresh_from_db()
        if finance_request.status != InvoiceFinanceRequestStatus.PENDING:
            return
        if invoice.status != InvoiceStatus.READY_TO_PAY or invoice.invoice_ticket_link:
            _fail_finance_request(finance_request, gettext("The invoice changed, so it was not sent to Finance."))
            return
        try:
            customer_request = create_request(
                finance_request_utils.SERVICE_DESK_ID,
                finance_request_utils.REQUEST_TYPE_ID,
                request_fields,
                form_answers,
            )
        except httpx.HTTPError as exc:
            # Unlike the upload, a create that may have reached Jira must not be sent again: it would
            # raise a second ticket for the same invoice.
            _retry_or_fail_finance_request(task, finance_request, exc, safe_to_resend=False)
            return
        except Exception:
            logger.exception("Finance request %s failed while creating the Jira request", finance_request.id)
            _fail_finance_request(finance_request, str(finance_request_utils.UNCONFIRMED_FINANCE_REQUEST_ERROR))
            return

        finance_request.status = InvoiceFinanceRequestStatus.SUBMITTED
        finance_request.issue_key = customer_request.key
        finance_request.error = ""
        finance_request.save(update_fields=["status", "issue_key", "error", "date_modified"])
        invoice.invoice_ticket_link = customer_request.url
        invoice.save(update_fields=["invoice_ticket_link"])


def _retry_or_fail_finance_request(task, finance_request, exc: httpx.HTTPError, safe_to_resend: bool):
    # A task run inline (local development) can't wait out a retry countdown; it would only raise
    # Celery's Retry into the request that queued it.
    can_retry = not task.request.is_eager and task.request.retries < task.max_retries
    if can_retry and _finance_request_error_is_retryable(exc, safe_to_resend):
        raise task.retry(exc=exc, countdown=60 * 2**task.request.retries)
    logger.error("Finance request %s failed: %r", finance_request.id, exc)
    _fail_finance_request(finance_request, _describe_finance_request_error(exc, safe_to_resend))


def _finance_request_error_is_retryable(exc: httpx.HTTPError, safe_to_resend: bool) -> bool:
    if isinstance(exc, httpx.HTTPStatusError):
        status_code = exc.response.status_code
        # Jira rejects a rate-limited call before acting on it; a server error may come after.
        return status_code == httpx.codes.TOO_MANY_REQUESTS or (safe_to_resend and status_code >= 500)
    if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)):
        return True  # the call never reached Jira
    return safe_to_resend and isinstance(exc, httpx.TransportError)


def _describe_finance_request_error(exc: httpx.HTTPError, safe_to_resend: bool) -> str:
    if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code < 500:
        try:
            jira_message = exc.response.json().get("errorMessage")
        except ValueError:
            jira_message = None
        if jira_message:
            return gettext("Jira rejected the request: %(message)s") % {"message": jira_message}
        return gettext("Jira rejected the request (HTTP %(status)s).") % {"status": exc.response.status_code}
    if not safe_to_resend and not isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)):
        return str(finance_request_utils.UNCONFIRMED_FINANCE_REQUEST_ERROR)
    return gettext("Jira could not be reached. Try again later.")


def _fail_finance_request(finance_request, error: str):
    finance_request.status = InvoiceFinanceRequestStatus.FAILED
    finance_request.error = error
    finance_request.save(update_fields=["status", "error", "date_modified"])


def _invoices_for_export(opportunity, invoice_ids):
    # Rendering a PDF reads the opportunity, its rate and any payment, so pull them in one query.
    return (
        PaymentInvoice.objects.filter(opportunity=opportunity, id__in=invoice_ids)
        .select_related("opportunity", "exchange_rate", "payment")
        .order_by("date", "invoice_number")
    )


def save_export(dataset: Dataset, file_name: str, export_format: str):
    content = dataset.export(export_format)
    if isinstance(content, str):
        content = content.encode()
    return save_export_file(file_name, content)


def save_export_file(file_name: str, content: bytes):
    return get_export_storage().save(file_name, ContentFile(content))


CLAIM_REMINDER_DAYS = 3


@celery_app.task()
def send_notification_inactive_users():
    opportunity_accesses = OpportunityAccess.objects.filter(
        opportunity__active=True,
        opportunity__end_date__gte=datetime.date.today(),
    ).select_related("opportunity", "user")
    claim_reminder_ids = set(_claim_reminder_due(opportunity_accesses).values_list("pk", flat=True))
    messages = []
    for access in opportunity_accesses:
        if access.pk in claim_reminder_ids:
            message = _get_claim_message(access)
        else:
            message = _get_inactive_message(access)
        if message:
            messages.append(message)
    queue_message_bulk(messages)
    # Marked only once ConnectID has taken the messages, so a failed run leaves them due for the next one.
    OpportunityAccess.objects.filter(pk__in=claim_reminder_ids).update(claim_reminder_sent_at=now())


@celery_app.task()
def auto_deactivate_ended_opportunities():
    cutoff = datetime.date.today() - datetime.timedelta(days=OPPORTUNITY_AUTO_DEACTIVATION_DAYS)
    opportunities = Opportunity.objects.filter(active=True, end_date__lte=cutoff)

    action = f"{__name__}.auto_deactivate_ended_opportunities"
    with pghistory.context(username=SYSTEM, action=action):
        opportunities.update(active=False)


@celery_app.task()
def auto_archive_test_opportunities():
    cutoff = datetime.date.today() - datetime.timedelta(days=OPPORTUNITY_AUTO_ARCHIVE_DAYS)
    Opportunity.objects.filter(is_test=True, archived=False, end_date__lte=cutoff).update(archived=True)


def _get_inactive_message(access: OpportunityAccess):
    has_claimed_opportunity = OpportunityClaim.objects.filter(opportunity_access=access).exists()
    if has_claimed_opportunity:
        message = _check_deliver_inactive(access)
    else:
        message = _get_learn_message(access)
    return message


def _claim_reminder_due(opportunity_accesses):
    """Unclaimed workers who haven't had the claim reminder, 3 or more days after they could first claim.

    That is the invite on a learn-less opportunity and finishing learning on one with a Learn app. "Or more" means
    a missed daily run sends it the next day instead of dropping it.
    """
    cutoff = localdate() - datetime.timedelta(days=CLAIM_REMINDER_DAYS)
    return opportunity_accesses.filter(
        Q(opportunity__learn_app__isnull=True, invited_date__date__lte=cutoff)
        | Q(opportunity__learn_app__isnull=False, completed_learn_date__date__lte=cutoff),
        claim_reminder_sent_at__isnull=True,
        opportunityclaim__isnull=True,
    )


def _get_claim_message(access: OpportunityAccess):
    name = access.opportunity.name
    if access.opportunity.learn_app_id is None:
        body = gettext("You have been invited to %(name)s. Please claim the opportunity to start delivering visits.")
    else:
        body = gettext(
            "You have completed your learning for %(name)s. Please claim the opportunity to start delivering visits."
        )
    # ConnectID adds notification_id, created and status when it stores the notification.
    return Message(
        usernames=[access.user.username],
        data={
            "action": "ccc_generic_opportunity",
            "title": gettext("Claim your job for %(name)s") % {"name": name},
            "body": body % {"name": name},
            "opportunity_uuid": str(access.opportunity.opportunity_id),
            "key": "claim_reminder",
            "require_app_sync": "false",
        },
    )


def _get_learn_message(access: OpportunityAccess):
    if _is_learning_stalled(access):
        return _get_resume_learning_message(access)


def _is_learning_stalled(access: OpportunityAccess) -> bool:
    """The worker's last module was exactly 3 days ago and they haven't finished learning.

    Workers who finished learning get the claim reminder instead (_claim_reminder_due).
    """
    last_user_learn_module = access.completedmodule_set.order_by("date").last()
    if not last_user_learn_module or not is_date_before(last_user_learn_module.date, days=3):
        return False
    return access.learn_progress != 100


def _get_resume_learning_message(access: OpportunityAccess):
    title = gettext(f"Resume your learning journey for {access.opportunity.name}")
    body = gettext(
        f"You have not completed your learning for {access.opportunity.name}. "
        "Please complete the learning modules to start delivering visits."
    )
    return Message(
        usernames=[access.user.username],
        data={
            "action": "ccc_learn_progress",
            "opportunity_id": str(access.opportunity.id),
            "opportunity_uuid": str(access.opportunity.opportunity_id),
            "title": title,
            "body": body,
        },
    )


def _check_deliver_inactive(access: OpportunityAccess):
    last_user_deliver_visit = access.uservisit_set.order_by("visit_date").last()
    if last_user_deliver_visit and is_date_before(last_user_deliver_visit.visit_date, days=2):
        return _get_deliver_message(access)


def _get_deliver_message(access: OpportunityAccess):
    return Message(
        usernames=[access.user.username],
        data={
            "action": "ccc_delivery_progress",
            "opportunity_id": str(access.opportunity.id),
            "opportunity_uuid": str(access.opportunity.opportunity_id),
            "title": gettext(f"Resume your job for {access.opportunity.name}"),
            "body": gettext(
                f"You have not completed your delivery visits for {access.opportunity.name}. "
                "To maximise your payout complete all the required service delivery."
            ),
        },
    )


@celery_app.task()
def send_payment_notification(opportunity_id: int, payment_ids: list[int]):
    opportunity = Opportunity.objects.get(pk=opportunity_id)
    messages = []
    for payment in Payment.objects.filter(pk__in=payment_ids).select_related("opportunity_access__user"):
        messages.append(
            Message(
                usernames=[payment.opportunity_access.user.username],
                data={
                    "action": "ccc_payment",
                    "opportunity_id": str(opportunity.id),
                    "opportunity_uuid": str(opportunity.opportunity_id),
                    "title": gettext("Payment received"),
                    "body": gettext(f"A payment is now available for {opportunity.name} Opportunity."),
                    "payment_id": str(payment.id),
                    "payment_uuid": str(payment.payment_id),
                },
            )
        )
    queue_message_bulk(messages)


@celery_app.task()
def send_push_notification_task(
    usernames: list[str],
    title: str,
    body: str,
    extra_data: dict[str, str] = None,
):
    data = {"title": title, "body": body}
    if extra_data is not None:
        data.update(extra_data)
    message = Message(usernames, data=data)
    send_message(message)


RETRYABLE_EXCS = (httpx.ReadTimeout, httpx.ConnectTimeout)


def _download_attachments(api_key, domain: str, xform_id: str, attachments: dict, user_visit=None):
    for name, blob in attachments.items():
        if name == "form.xml":
            continue
        url = f"{api_key.hq_server.url}/a/{domain}/api/form/attachment/{xform_id}/{name}"
        _save_attachment(api_key, url, name, blob, xform_id, user_visit)


def _fetch_hq_attachment(api_key, url):
    response = httpx.get(
        url,
        headers={"Authorization": f"ApiKey {api_key.user.email}:{api_key.api_key}"},
    )
    return response.content


def _save_attachment(api_key, url, name, blob, xform_id, user_visit=None):
    content_type = blob.get("content_type") or ""
    if user_visit is not None and content_type.startswith("audio/"):
        model, lookup = AudioAttachment, {"user_visit": user_visit, "name": name}
    else:
        model, lookup = BlobMeta, {"parent_id": xform_id, "name": name}

    with transaction.atomic():
        obj, created = model.objects.get_or_create(
            **lookup,
            defaults={
                "content_length": blob["length"],
                "content_type": blob["content_type"],
            },
        )
        if not created:
            # attachment already exists
            return
        content = _fetch_hq_attachment(api_key, url)
        default_storage.save(str(obj.blob_id), ContentFile(content, name))


@celery_app.task(
    bind=True,
    autoretry_for=RETRYABLE_EXCS,
    retry_kwargs={"max_retries": 5},
    retry_backoff=True,
    retry_backoff_max=300,
    retry_jitter=True,
)
def download_user_visit_attachments(self, user_visit_id: int):
    user_visit = UserVisit.objects.get(id=user_visit_id)
    api_key = user_visit.opportunity.api_key
    domain = user_visit.opportunity.deliver_app.cc_domain
    attachments = user_visit.form_json.get("attachments", {})
    _download_attachments(api_key, domain, user_visit.xform_id, attachments, user_visit=user_visit)


@celery_app.task(
    bind=True,
    autoretry_for=RETRYABLE_EXCS,
    retry_kwargs={"max_retries": 5},
    retry_backoff=True,
    retry_backoff_max=300,
    retry_jitter=True,
)
def download_inaccessibility_request_attachments(self, xform_id: str, attachments: dict):
    request_obj = WorkAreaInaccessibilityRequest.objects.select_related(
        "work_area__opportunity__deliver_app", "work_area__opportunity__api_key"
    ).get(xform_id=xform_id)
    api_key = request_obj.work_area.opportunity.api_key
    domain = request_obj.work_area.opportunity.deliver_app.cc_domain
    _download_attachments(api_key, domain, xform_id, attachments)


@celery_app.task()
def bulk_approve_completed_work():
    access_objects = OpportunityAccess.objects.filter(
        opportunity__active=True,
        opportunity__end_date__gte=datetime.date.today(),
        opportunity__auto_approve_payments=True,
        suspended=False,
    )
    for access in access_objects:
        completed_works = access.completedwork_set.exclude(status=CompletedWorkStatus.rejected)
        update_status(completed_works, access, compute_payment=True)


def get_payment_upload_key(opp_id):
    return f"bulk_update_payments_opportunity_{opp_id}"


def get_payment_import_result_message(status):
    """Build the (message, is_error) banner shown after an import that produced no row errors.

    No payments uploaded is treated as an error so it surfaces as a red banner.
    """
    count = len(status)
    if not count:
        return "No payments were uploaded.", True
    message = ngettext(
        "Payment status uploaded successfully for %(count)d user.",
        "Payment status uploaded successfully for %(count)d users.",
        count,
    ) % {"count": count}
    return message, False


@celery_app.task(bind=True)
def bulk_update_payments_task(self, opportunity_id: int, file_path: str, file_format: str):
    from commcare_connect.opportunity.visit_import import ImportException, bulk_update_payments, get_imported_dataset

    with cache.lock(get_payment_upload_key(opportunity_id), timeout=600):
        set_task_progress(self, "Payment Record Import is in progress.")
        errors = {}
        try:
            with default_storage.open(file_path, "rb") as f:
                dataset = get_imported_dataset(f, file_format)
                headers = dataset.headers or []
                rows = list(dataset)

            status = bulk_update_payments(opportunity_id, headers, rows)
            message, is_error = get_payment_import_result_message(status)
        except ImportException as e:
            message = f"Payment Import failed: {e.message}"
            errors = e.errors
            is_error = True
        except Exception:
            # The detail goes to the log rather than the banner, which is read by org members.
            logger.exception("Payment import failed for opportunity %s", opportunity_id)
            message = "Unexpected error during payment import. Please try again."
            is_error = True
        finally:
            default_storage.delete(file_path)

        set_task_progress(self, message, is_complete=True, is_error=is_error, errors=errors)


@celery_app.task(bind=True)
def bulk_update_visit_status_task(
    self, opportunity_id: int, file_path: str, file_format: str, tracking_info: dict = None
):
    from commcare_connect.opportunity.visit_import import (
        ImportException,
        bulk_update_visit_status,
        get_imported_dataset,
    )

    set_task_progress(self, gettext("Visit Verification Import is in progress."))
    is_error = False
    try:
        with default_storage.open(file_path, "rb") as f:
            dataset = get_imported_dataset(f, file_format)
            headers = dataset.headers or []
            rows = list(dataset)

        status = bulk_update_visit_status(opportunity_id, headers, rows)
        messages = _visit_import_result_messages(status)
        if tracking_info:
            _send_visit_import_events(status, tracking_info)
    except ImportException as e:
        messages = [gettext("Visit status import failed: %(error)s") % {"error": e.message}]
        is_error = True
    except Exception:
        # The detail goes to the log rather than the status modal, which is read by org members.
        logger.exception("Visit status import failed for opportunity %s", opportunity_id)
        messages = [gettext("Unexpected error during visit status import. Please try again.")]
        is_error = True
    finally:
        default_storage.delete(file_path)

    # One paragraph per message, so the result reads as separate blocks in the status modal.
    message = "".join(f"<p>{m}</p>" for m in messages)
    set_task_progress(self, message, is_complete=True, is_error=is_error)


def _visit_import_result_messages(status) -> list[str]:
    messages = [f"{gettext('Visit status import complete.')}<br>{status.get_summary_message()}"]
    if status.missing_visits:
        messages.append(status.get_missing_message())
    if status.locked_visits:
        messages.append(status.get_locked_message())
    return messages


def _send_visit_import_events(status, tracking_info: dict):
    tracking_info = GATrackingInfo.from_dict(tracking_info)
    total = len(status.seen_visits)
    events = [
        Event("visit_import_approved", {"updated": status.approved_count, "total": total}),
        Event("visit_import_rejected", {"updated": status.rejected_count, "total": total}),
    ]
    for event in events:
        event.add_tracking_info(tracking_info)
    send_event_task.delay(tracking_info.client_id, _serialize_events(events))


@celery_app.task()
def bulk_update_payment_accrued(opportunity_id, user_ids: list):
    """Updates payment accrued for completed and approved CompletedWork instances."""
    access_objects = OpportunityAccess.objects.filter(opportunity=opportunity_id, user__in=user_ids, suspended=False)
    for access in access_objects:
        with cache.lock(f"update_payment_accrued_lock_{access.id}", timeout=900):
            completed_works = access.completedwork_set.exclude(status=CompletedWorkStatus.rejected).select_related(
                "payment_unit"
            )
            update_status(completed_works, access, compute_payment=True)


@quickcache(vary_on=["url"], timeout=60 * 60 * 24)
def request_rates(url):
    response = httpx.get(url)
    rates = response.json()["rates"]
    return rates


@celery_app.task()
def fetch_exchange_rates(date=None, currency=None):
    base_url = "https://openexchangerates.org/api"

    if date is None:
        # fetch for the first of the month
        date = datetime.date.today().replace(day=1)
    url = f"{base_url}/historical/{date.strftime('%Y-%m-%d')}.json"
    url = f"{url}?app_id={settings.OPEN_EXCHANGE_RATES_API_ID}"
    rates = request_rates(url)

    if currency is None:
        currencies = Opportunity.objects.values_list("currency__code", flat=True).distinct()
        for currency in currencies:
            rate = rates.get(currency)
            if rate is None:
                message = f"Invalid currency for opportunity: {currency}"
                sentry_sdk.capture_message(message=message, level="error")
                continue
            ExchangeRate.objects.create(currency_code=currency, rate=rate, rate_date=date)
    else:
        # Parsing it to decimal otherwise the returned object rate will still be in float.
        rate = Decimal(rates[currency])
        return ExchangeRate.objects.create(currency_code=currency, rate=rate, rate_date=date)


@celery_app.task()
def issue_user_credentials():
    """Runs daily to issue credentials to users who have earned them."""
    UserCredentialIssuer.run()


@celery_app.task()
def submit_credentials_to_personalid_task():
    UserCredentialIssuer.submit_user_credentials()


@celery_app.task()
def send_invoice_paid_mail(opportunity_id, invoice_ids):
    logger.info(f"Sending invoice paid notification for opportunity {opportunity_id} and invoices {invoice_ids}")
    opportunity = Opportunity.objects.select_related("organization").get(pk=opportunity_id)
    nm_org = opportunity.organization
    recipient_emails = nm_org.get_member_emails()
    if not recipient_emails:
        logger.info(f"No recipient emails found for organization {nm_org.slug}. Skipping invoice paid email.")
        return

    invoices = PaymentInvoice.objects.filter(id__in=invoice_ids)

    base_invoice_list_url = build_absolute_uri(
        None,
        reverse(
            "opportunity:invoice_list",
            kwargs={"org_slug": nm_org.slug, "opp_id": opportunity.opportunity_id},
        ),
    )

    for invoice in invoices:
        subject = f"[{opportunity.name}] Invoice {invoice.invoice_number} Has Been Paid"
        invoice_url = f"{base_invoice_list_url}?highlight={invoice.invoice_number}"
        context = {
            "invoice": invoice,
            "invoice_url": invoice_url,
            "opportunity": opportunity,
        }

        text_body = render_to_string(
            "opportunity/email/invoice_paid.txt",
            context,
        )
        html_body = render_to_string(
            "opportunity/email/invoice_paid.html",
            context,
        )
        send_mail(
            subject=subject,
            message=text_body,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=recipient_emails,
            html_message=html_body,
        )


@celery_app.task()
def generate_automated_service_delivery_invoice():
    CHUNK_SIZE = 100
    end_date_prev_month = get_end_date_previous_month()

    created_invoices_ids = []

    for opportunity in Opportunity.objects.filter(
        active=True, is_test=False, start_date__gte=OPPORTUNITY_AUTO_INVOICE_START_DATE
    ).iterator(chunk_size=CHUNK_SIZE):
        try:
            window_start = get_start_date_for_invoice(opportunity)
            # Below indicates there are no unbilled completed works to invoice in previous month or earlier
            if window_start > end_date_prev_month:
                continue

            invoice_id = _bill_opportunity(opportunity, window_start, end_date_prev_month)
            if invoice_id:
                created_invoices_ids.append(invoice_id)
        except Exception:
            logger.exception(
                "Automated invoicing failed for Opportunity %s (%s)", opportunity.name, opportunity.opportunity_id
            )
            continue

    _send_auto_invoice_created_notification(created_invoices_ids)


def _bill_opportunity(opportunity, window_start, end_date):
    """Bill one opportunity for this window: create its service delivery invoice and freeze its
    line items in a single transaction. Returns the invoice id, or None if nothing was billable.

    Scoped to one opportunity so the FOR UPDATE locks are released as soon as that opportunity is
    done, instead of being held across a whole batch.
    """
    invoice = PaymentInvoice(
        opportunity=opportunity,
        date=datetime.datetime.utcnow(),
        start_date=window_start,
        end_date=end_date,
        status=InvoiceStatus.PENDING_NM_REVIEW,
        invoice_number=generate_invoice_number(),
        service_delivery=True,
    )
    with transaction.atomic():
        if not bill_invoice(invoice, start_date=window_start, end_date=end_date):
            return None
        return invoice.id


def _send_auto_invoice_created_notification(invoice_ids):
    invoices = PaymentInvoice.objects.filter(id__in=invoice_ids).select_related("opportunity__organization")
    org_invoices_map = {}
    for invoice in invoices:
        org = invoice.opportunity.organization
        if org.id not in org_invoices_map:
            org_invoices_map[org.id] = {"organization": org, "invoices": []}

        org_invoices_map[org.id]["invoices"].append(
            {
                "opportunity": invoice.opportunity,
                "invoice": invoice,
                "invoice_url": build_absolute_uri(
                    None,
                    reverse(
                        "opportunity:invoice_review",
                        kwargs={
                            "org_slug": org.slug,
                            "opp_id": invoice.opportunity.opportunity_id,
                            "pk": invoice.payment_invoice_id,
                        },
                    ),
                ),
            }
        )

    for org_item in org_invoices_map.values():
        try:
            organization = org_item["organization"]
            recipient_emails = organization.get_member_emails()
            if not recipient_emails:
                continue

            subject = f"[{organization.name}] Automated Service Delivery Invoices Created"
            context = {
                "organization": organization,
                "invoices_items": org_item["invoices"],
            }

            text_body = render_to_string(
                "opportunity/email/automated_invoice_created.txt",
                context,
            )
            html_body = render_to_string(
                "opportunity/email/automated_invoice_created.html",
                context,
            )
            send_mail(
                subject=subject,
                message=text_body,
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=recipient_emails,
                html_message=html_body,
            )
        except Exception as e:
            logger.error(f"Error sending automated invoice created email for organization {organization.slug}: {e}")


@celery_app.task()
def send_task_assignment_notification(assigned_task_id: int):
    assigned_task = AssignedTask.objects.select_related(
        "opportunity_access__user",
        "opportunity_access__opportunity",
    ).get(pk=assigned_task_id)
    access = assigned_task.opportunity_access
    message = Message(
        usernames=[access.user.username],
        data={
            "action": "ccc_generic_opportunity",
            "title": "New Task Assigned",
            "body": "A task has been assigned to you. You must complete it before continuing Delivery activities.",
            "opportunity_uuid": str(access.opportunity.opportunity_id),
            "opportunity_status": "delivery",
            "key": "task_assignment",
            "session_endpoint_id": "cc_app_home",
        },
    )
    send_message(message)


@celery_app.task()
def send_task_completion_notification(assigned_task_id: int):
    assigned_task = AssignedTask.objects.select_related(
        "opportunity_access__user",
        "opportunity_access__opportunity",
        "task_type",
    ).get(pk=assigned_task_id)
    access = assigned_task.opportunity_access
    message = Message(
        usernames=[access.user.username],
        data={
            "action": "ccc_generic_opportunity",
            "title": "Task Completed",
            "body": f"You have completed the task '{assigned_task.task_type.name}'.",
            "opportunity_uuid": str(access.opportunity.opportunity_id),
            "opportunity_status": "delivery",
            "key": "task_completion",
            "session_endpoint_id": "cc_app_home",
        },
        send_push=False,
    )
    send_message(message)


@celery_app.task()
def notify_user_for_scored_assessment(assessment_pk):
    assessment = Assessment.objects.get(pk=assessment_pk)
    user = assessment.user
    opportunity = assessment.opportunity
    message = Message(
        usernames=[user.username],
        data={
            "action": "ccc_generic_opportunity",
            "key": "scored_assessment",
            "opportunity_status": "learn",
            "opportunity_id": str(opportunity.id),  # added for backward compatibility
            "opportunity_uuid": str(opportunity.opportunity_id),
            "title": "Update on your Assessment",
            "body": f"Assessment for opportunity '{opportunity.name}' scored, check your status",
        },
    )
    send_message(message)
