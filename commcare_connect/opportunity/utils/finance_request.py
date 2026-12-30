"""The Finance payment request for an invoice: a ticket on the Project Finance Jira service desk.

Connect raises "Project Finance - Request to Process and Pay an External Invoice/Bill" (FIN request
type 186). Almost every field on it is a question on an attached Jira Form, answered by question ID
using the form's own choice IDs. The IDs here are copied from Finance's form, so they need updating
if Finance edits it.
"""

import datetime

from django.utils.formats import date_format
from django.utils.timezone import now
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from commcare_connect.opportunity.models import (
    InvoiceFinanceRequest,
    InvoiceFinanceRequestPriority,
    InvoiceFinanceRequestStatus,
    InvoiceStatus,
    Payment,
)
from commcare_connect.opportunity.utils.invoice_line_items import get_invoice_service_summary, invoice_period_label

SERVICE_DESK_ID = "19"
REQUEST_TYPE_ID = "186"

# The submit task gives up well within this, retries included, so a request still pending after this
# has lost its task, e.g. to a worker stopped during a deploy.
STUCK_FINANCE_REQUEST_TIMEOUT = datetime.timedelta(minutes=30)
UNCONFIRMED_FINANCE_REQUEST_ERROR = _(
    "Jira did not confirm the request, so it may have been created. Check with Finance before submitting it again."
)


class Question:
    PRIORITY = "2"
    URGENT_REASON = "61"
    EXPEDITED_REASON = "62"
    APPROVED = "19"
    APPROVER_NAME = "21"
    CONTRACTED_ENTITY = "63"
    STATEMENT_PERIOD = "71"
    NEW_VENDOR = "64"
    INVOICE_UPLOAD = "68"
    GL_ACCOUNT = "27"
    PROJECT_NAME = "29"
    SUBDIVISION = "36"
    MULTIPLE_ACCOUNTS = "37"
    BRIEF_DESCRIPTION = "45"
    ADDITIONAL_INFORMATION = "59"


PRIORITY_CHOICE_IDS = {
    InvoiceFinanceRequestPriority.URGENT: "1",
    InvoiceFinanceRequestPriority.EXPEDITED: "2",
    InvoiceFinanceRequestPriority.STANDARD: "3",
}
# The turnaround times are Finance's.
PRIORITY_CHOICES = [
    (InvoiceFinanceRequestPriority.URGENT, _("Urgent (payment within 1 business day)")),
    (InvoiceFinanceRequestPriority.EXPEDITED, _("Expedited (payment in 3-7 business days)")),
    (InvoiceFinanceRequestPriority.STANDARD, _("Standard (payment within 30 days of the invoice date)")),
]
# Finance's form requires a reason for paying faster than its standard 30 days. Expedited is the usual
# priority for these payments, so the PM isn't asked for one.
EXPEDITED_REASON = (
    "Connect payments to local organizations are processed as Expedited by default, as agreed with Finance."
)
# The shortest reason Finance's form accepts.
MIN_REASON_LENGTH = 5

APPROVED_WITH_INTERNAL_APPROVAL = "1"
NEW_VENDOR_YES = "1"
NEW_VENDOR_NO = "2"
SUBDIVISION_CONNECT_DELIVERY = "50"
SINGLE_GL_ACCOUNT_AND_SUBDIVISION = "2"

CONTRACTED_ENTITY_CHOICES = [
    ("1", _("INC - Dimagi, Inc.")),
    ("2", _("DSA - Dimagi South Africa")),
    ("3", _("DSI - Dimagi Software Innovations India")),
]

# Direct accounts are for project expenses and need the Salesforce project name.
DIRECT_GL_ACCOUNTS = [
    ("1", "Direct Communications"),
    ("2", "Direct Consulting"),
    ("3", "Direct Project Equipment"),
    ("66", "Direct Sub-Contracts"),
    ("4", "Direct Translations Services"),
    ("26", "Other Direct Costs"),
]

# Overhead accounts are for costs Dimagi bears. Finance's form also lists Fringe, G&A, hosting and
# payroll accounts; none of those apply to paying an organization for Connect delivery.
OVERHEAD_GL_ACCOUNTS = [
    ("30", "Overhead - Consulting & Subcontracts"),
    ("65", "Overhead - Engagement and Events"),
    ("45", "Overhead - Online Services"),
    ("53", "Overhead - Translation Services"),
]

GL_ACCOUNT_CHOICES = [(_("Direct"), DIRECT_GL_ACCOUNTS), (_("Overhead"), OVERHEAD_GL_ACCOUNTS)]


def requires_project_name(gl_account: str) -> bool:
    return gl_account in dict(DIRECT_GL_ACCOUNTS)


def can_submit_finance_request(invoice) -> bool:
    """Only approved invoices go to Finance, once each; a failed submission can be sent again.

    An invoice whose ticket link was filled in by hand already has a Finance ticket.
    """
    if invoice.status != InvoiceStatus.READY_TO_PAY or invoice.invoice_ticket_link:
        return False
    existing = getattr(invoice, "finance_request", None)
    return existing is None or existing.status == InvoiceFinanceRequestStatus.FAILED


def fail_stuck_finance_request(invoice):
    """Fail the invoice's request if it has been pending for longer than its task can take, so it can be resent."""
    finance_request = getattr(invoice, "finance_request", None)
    if finance_request is None or finance_request.status != InvoiceFinanceRequestStatus.PENDING:
        return
    # Conditional, so a task that finishes in the meantime is not overwritten.
    failed = InvoiceFinanceRequest.objects.filter(
        pk=finance_request.pk,
        status=InvoiceFinanceRequestStatus.PENDING,
        date_modified__lt=now() - STUCK_FINANCE_REQUEST_TIMEOUT,
    ).update(
        status=InvoiceFinanceRequestStatus.FAILED,
        error=str(UNCONFIRMED_FINANCE_REQUEST_ERROR),
        date_modified=now(),
    )
    if failed:
        finance_request.refresh_from_db()


def get_previous_finance_request(opportunity):
    """The opportunity's most recent request, whose answers prefill the next one."""
    return InvoiceFinanceRequest.objects.filter(invoice__opportunity=opportunity).order_by("-date_created").first()


def suggest_new_vendor(organization) -> bool:
    """Whether Dimagi would be paying this organization for the first time, as far as Connect knows.

    Payments made outside Connect are invisible here, so this is only a suggestion for the PM.
    """
    paid_before = Payment.objects.filter(invoice__opportunity__organization=organization).exists()
    requested_before = InvoiceFinanceRequest.objects.filter(
        invoice__opportunity__organization=organization, status=InvoiceFinanceRequestStatus.SUBMITTED
    ).exists()
    return not (paid_before or requested_before)


def build_request_fields(finance_request) -> dict:
    invoice = finance_request.invoice
    summary = gettext("Connect Payment request: %(organization)s %(period)s") % {
        "organization": invoice.opportunity.organization.name,
        "period": invoice_period_label(invoice),
    }
    return {"summary": summary}


def build_form_answers(finance_request, invoice_attachment_id: str) -> dict:
    invoice = finance_request.invoice
    answers = {
        Question.PRIORITY: {"choices": [PRIORITY_CHOICE_IDS[finance_request.priority]]},
        Question.APPROVED: {"choices": [APPROVED_WITH_INTERNAL_APPROVAL]},
        Question.APPROVER_NAME: {"text": _approver(finance_request)["name"]},
        Question.CONTRACTED_ENTITY: {"choices": [finance_request.contracted_entity]},
        Question.STATEMENT_PERIOD: {"text": invoice_period_label(invoice)},
        Question.NEW_VENDOR: {"choices": [NEW_VENDOR_YES if finance_request.new_vendor else NEW_VENDOR_NO]},
        Question.INVOICE_UPLOAD: {"files": [invoice_attachment_id]},
        Question.GL_ACCOUNT: {"choices": [finance_request.gl_account]},
        Question.SUBDIVISION: {"choices": [SUBDIVISION_CONNECT_DELIVERY]},
        Question.MULTIPLE_ACCOUNTS: {"choices": [SINGLE_GL_ACCOUNT_AND_SUBDIVISION]},
        Question.BRIEF_DESCRIPTION: {"text": _brief_description(invoice)},
        Question.ADDITIONAL_INFORMATION: {"adf": _to_adf(get_additional_information_lines(finance_request))},
    }
    # The form only shows each reason question for its own priority.
    if finance_request.priority == InvoiceFinanceRequestPriority.URGENT:
        answers[Question.URGENT_REASON] = {"text": finance_request.note}
    elif finance_request.priority == InvoiceFinanceRequestPriority.EXPEDITED:
        answers[Question.EXPEDITED_REASON] = {"text": EXPEDITED_REASON}
    # The form only shows, and only accepts, a project name for Direct accounts.
    if requires_project_name(finance_request.gl_account):
        answers[Question.PROJECT_NAME] = {"text": finance_request.project_name}
    return answers


def get_additional_information_lines(finance_request) -> list[str]:
    """The request's full description, one entry per line, in the shape Finance asked for."""
    invoice = finance_request.invoice
    opportunity = invoice.opportunity
    currency = opportunity.currency_code
    approver = _approver(finance_request)

    lines = []
    if finance_request.note:
        lines += [gettext("Note from the Program Manager:"), *finance_request.note.splitlines()]
    lines += [
        gettext("Vendor: %(name)s") % {"name": opportunity.organization.name},
        gettext("Connect Opportunity: %(name)s") % {"name": opportunity.name},
        gettext("Invoice: %(number)s") % {"number": invoice.invoice_number},
        gettext("Description of services:"),
    ]
    lines += [
        f"- {line.label}: {currency} {_money(line.amount_local)}" for line in get_invoice_service_summary(invoice)
    ]
    total = gettext("Total: %(currency)s %(amount)s") % {"currency": currency, "amount": _money(invoice.amount)}
    if invoice.amount_usd is not None:
        total += f" (USD {_money(invoice.amount_usd)})"
    lines.append(total)
    if approver["date"]:
        lines.append(gettext("Approved by %(name)s on %(date)s") % approver)
    else:
        lines.append(gettext("Approved by %(name)s") % approver)
    lines.append(
        gettext("Submitted for CommCare Connect by %(user)s") % {"user": _user_label(finance_request.submitted_by)}
    )
    return lines


def _approver(finance_request) -> dict:
    """The PM who approved the invoice for payment, falling back to the person submitting it.

    Invoices approved before approvals were recorded have no certification to read, and an approval
    recorded without the approver's email has no name.
    """
    certification = finance_request.invoice.pm_certification
    if certification and certification["name"]:
        return {"name": certification["name"], "date": date_format(certification["certified_at"], "DATE_FORMAT")}
    return {"name": _user_label(finance_request.submitted_by), "date": None}


def _brief_description(invoice) -> str:
    return gettext("Connect payment to %(organization)s for %(opportunity)s, invoice %(number)s") % {
        "organization": invoice.opportunity.organization.name,
        "opportunity": invoice.opportunity.name,
        "number": invoice.invoice_number,
    }


def _user_label(user) -> str:
    if user is None:
        return gettext("Unknown user")
    return f"{user.name} ({user.email})" if user.name else user.email


def _money(amount) -> str:
    return f"{amount:,.2f}"


def _to_adf(lines: list[str]) -> dict:
    """Atlassian Document Format for a rich text answer, one paragraph per line."""
    return {
        "version": 1,
        "type": "doc",
        "content": [{"type": "paragraph", "content": [{"type": "text", "text": line}]} for line in lines if line],
    }
