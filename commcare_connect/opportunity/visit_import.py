import codecs
import csv
import datetime
from collections import defaultdict
from dataclasses import astuple, dataclass
from decimal import Decimal, InvalidOperation
from functools import partial
from itertools import chain
from zipfile import BadZipFile

from django.core.cache import cache
from django.core.files.uploadedfile import UploadedFile
from django.db import transaction
from django.db.models import Q
from django.utils.html import escape, format_html
from django.utils.timezone import now
from django.utils.translation import gettext, ngettext
from openpyxl.utils.exceptions import InvalidFileException
from tablib import Dataset
from tablib.exceptions import TablibException

from commcare_connect.microplanning.services import update_work_area_statuses
from commcare_connect.opportunity.models import (
    CompletedWorkStatus,
    ExchangeRate,
    Opportunity,
    OpportunityAccess,
    Payment,
    UserVisit,
    VisitReviewStatus,
    VisitValidationStatus,
)
from commcare_connect.opportunity.tasks import bulk_update_payment_accrued, send_payment_notification
from commcare_connect.opportunity.utils.completed_work import update_status, update_work_payment_date
from commcare_connect.utils.file import get_file_extension
from commcare_connect.utils.itertools import batched

VISIT_ID_COL = "visit id"
STATUS_COL = "status"
USERNAME_COL = "username"
AMOUNT_COL = "payment amount"
PAYMENT_DATE_COL = "payment date (yyyy-mm-dd)"
REASON_COL = "rejected reason"
JUSTIFICATION_COL = "justification"
REQUIRED_COLS = [VISIT_ID_COL, STATUS_COL]
PAYMENT_METHOD_COL = "payment method"
PAYMENT_OPERATOR_COL = "payment operator"
REVIEW_STATUS_COL = "program manager review"

# Imported files carry a header line, so the first row of data is line 2 of the file.
FIRST_DATA_ROW_NUMBER = 2

# The file formats get_imported_dataset() is able to read.
PAYMENT_IMPORT_FORMATS = ("csv", "xlsx")

# The most visit ids an import result names per problem, so a large file still gives a short result.
MAX_LISTED_VISITS = 10

# Every column a payment import file must carry, in the order the export writes them.
PAYMENT_COLS = [USERNAME_COL, AMOUNT_COL, PAYMENT_DATE_COL, PAYMENT_METHOD_COL, PAYMENT_OPERATOR_COL]


class ImportException(Exception):
    def __init__(self, message, errors=None):
        super().__init__(message)
        self.message = message
        # {description: [row numbers]}
        self.errors = errors or {}


class RowDataError(Exception):
    """One or more problems with a single imported row."""

    def __init__(self, *reasons):
        super().__init__(*reasons)
        self.reasons = list(reasons)


class InvalidValueError(RowDataError):
    pass


@dataclass
class VisitImportStatus:
    seen_visits: set[str]
    missing_visits: set[str]
    locked_visits: set[str]
    approved_count: int = 0
    rejected_count: int = 0

    def __len__(self):
        return len(self.seen_visits)

    def get_missing_message(self):
        return self._create_message(
            self.missing_visits,
            ngettext(
                "%(count)d visit was not found:",
                "%(count)d visits were not found:",
                len(self.missing_visits),
            ),
        )

    def get_locked_message(self):
        return self._create_message(
            self.locked_visits,
            ngettext(
                "%(count)d visit could not be updated as it has already been marked as accepted:",
                "%(count)d visits could not be updated as they have already been marked as accepted:",
                len(self.locked_visits),
            ),
        )

    def get_summary_message(self):
        approved = ngettext(
            "%(count)d visit approved",
            "%(count)d visits approved",
            self.approved_count,
        ) % {"count": self.approved_count}
        rejected = ngettext(
            "%(count)d visit rejected",
            "%(count)d visits rejected",
            self.rejected_count,
        ) % {"count": self.rejected_count}
        # Translators: the two parts are "N visits approved" and "N visits rejected".
        return gettext("%(approved)s, %(rejected)s.") % {"approved": approved, "rejected": rejected}

    def _create_message(self, visits, heading):
        """`heading` is an ngettext string with a %(count)d placeholder for the number of visits."""
        return format_html("{}<br>{}", heading % {"count": len(visits)}, format_visit_ids(visits))


def format_visit_ids(visit_ids):
    """The ids as an escaped, comma-separated list, cut short after MAX_LISTED_VISITS.

    A file can name thousands of bad visits; list enough to spot the problem, then count the rest.
    """
    listed = sorted(visit_ids)[:MAX_LISTED_VISITS]
    text = ", ".join(str(v_id) for v_id in listed)
    if len(visit_ids) > len(listed):
        remaining = len(visit_ids) - len(listed)
        text += ngettext(" and %(count)d more", " and %(count)d more", remaining) % {"count": remaining}
    return escape(text)


@dataclass
class PaymentImportStatus:
    seen_users: set[str]

    def __len__(self):
        return len(self.seen_users)


@dataclass
class VisitData:
    status: VisitValidationStatus = VisitValidationStatus.pending
    reason: str = ""
    justification: str | None = ""

    def __iter__(self):
        return iter(astuple(self))


def bulk_update_visit_status(opportunity_id: int, headers: list[str], rows: list[list]):
    opportunity = Opportunity.objects.get(id=opportunity_id)
    headers = [header.lower() for header in headers]
    data_by_visit_id = get_data_by_visit_id(headers, rows)
    visit_ids = list(data_by_visit_id.keys())
    missing_visits = set()
    locked_visits = set()
    seen_visits = set()
    user_ids = set()
    approved_work_area_ids = set()
    approved_count = 0
    rejected_count = 0
    with transaction.atomic():
        missing_justifications = []
        missing_reasons = []
        for visit_batch in batched(visit_ids, 100):
            to_update = []
            visits = UserVisit.objects.filter(xform_id__in=visit_batch, opportunity=opportunity)
            for visit in visits:
                seen_visits.add(visit.xform_id)
                visit_data = data_by_visit_id[visit.xform_id]
                status, reason, justification = visit_data
                changed = False
                if visit.review_status == VisitReviewStatus.agree:
                    locked_visits.add(visit.xform_id)
                    continue
                if visit.status != status:
                    visit.status = status
                    if status == VisitValidationStatus.approved:
                        visit.review_created_on = now()
                        if visit.flagged and not justification:
                            missing_justifications.append(visit.xform_id)
                            continue
                        approved_count += 1
                    elif status == VisitValidationStatus.rejected:
                        # Only a new rejection needs a reason: the export also carries visits the system
                        # rejected without one, and re-importing those unchanged must still work.
                        if not reason:
                            missing_reasons.append(visit.xform_id)
                            continue
                        rejected_count += 1
                    changed = True
                if status == VisitValidationStatus.rejected and reason and reason != visit.reason:
                    visit.reason = reason
                    changed = True
                if justification and justification != visit.justification:
                    visit.justification = justification
                    changed = True

                if changed:
                    to_update.append(visit)
                user_ids.add(visit.user_id)

            UserVisit.objects.bulk_update(
                to_update, fields=["status", "reason", "review_created_on", "justification", "status_modified_date"]
            )
            approved_work_area_ids.update(
                visit.work_area_id
                for visit in to_update
                if visit.work_area_id and visit.status == VisitValidationStatus.approved
            )
            missing_visits |= set(visit_batch) - seen_visits

        # Raised after every batch, so the message names all of them; the transaction undoes the writes.
        if missing_justifications:
            raise ImportException(get_missing_justification_message(missing_justifications))
        if missing_reasons:
            raise ImportException(get_missing_reason_message(missing_reasons))

        # Last, because the areas stay locked until commit and form submissions for them wait.
        update_work_area_statuses(opportunity, approved_work_area_ids)
    bulk_update_payment_accrued.delay(opportunity.id, list(user_ids))
    return VisitImportStatus(seen_visits, missing_visits, locked_visits, approved_count, rejected_count)


def get_missing_reason_message(visit_ids):
    return ngettext(
        "Rejected reason is required for rejected visit: %(ids)s",
        "Rejected reason is required for rejected visits: %(ids)s",
        len(visit_ids),
    ) % {"ids": format_visit_ids(visit_ids)}


def get_missing_justification_message(visits_ids):
    return ngettext(
        "Justification is required for flagged visit: %(ids)s",
        "Justification is required for flagged visits: %(ids)s",
        len(visits_ids),
    ) % {"ids": format_visit_ids(visits_ids)}


def update_payment_accrued(opportunity: Opportunity, users: list, incremental=False):
    """Updates payment accrued for completed and approved CompletedWork instances.
    Skips already processed completed works when incremental is true."""

    access_objects = OpportunityAccess.objects.filter(user__in=users, opportunity=opportunity, suspended=False)

    for access in access_objects:
        update_payment_accrued_for_user(access, incremental)


def update_payment_accrued_for_user(opportunity_access, incremental, completed_work_id=None):
    """Recalculate payment for the access's CompletedWork records.
    When incremental, CompletedWork already fully processed (approved, with its
    payment already computed) is skipped for performance. Pass completed_work_id
    to always include that specific record regardless — e.g. a CompletedWork that
    was already approved but just received another auto-approved visit (duplicate
    entity submission), whose payment total is now stale.
    """
    incremental_filter = Q()
    if incremental:
        incremental_filter = Q(saved_approved_count=0) & ~Q(status=CompletedWorkStatus.approved)
        if completed_work_id is not None:
            incremental_filter |= Q(id=completed_work_id)

    with cache.lock(f"update_payment_accrued_lock_{opportunity_access.id}", timeout=900):
        completed_works = opportunity_access.completedwork_set.filter(incremental_filter).select_related(
            "payment_unit"
        )
        update_status(completed_works, opportunity_access, compute_payment=True)


def get_data_by_visit_id(headers, rows) -> dict[int, VisitData]:
    if not headers:
        raise ImportException("The uploaded file did not contain any headers")

    visit_col_index = _get_header_index(headers, VISIT_ID_COL)
    status_col_index = _get_header_index(headers, STATUS_COL)
    reason_col_index = _get_header_index(headers, REASON_COL)
    justification_col_index = _get_header_index(headers, JUSTIFICATION_COL, required=False)
    data_by_visit_id = {}
    invalid_status_visits = []
    for row in rows:
        row = list(row)
        visit_id = str(row[visit_col_index])
        # A spreadsheet cell can be empty or a number, not only text.
        status_raw = str(row[status_col_index] or "").lower().strip().replace(" ", "_")
        visit_data = VisitData()
        try:
            visit_data.status = VisitValidationStatus[status_raw]
        except KeyError:
            invalid_status_visits.append(visit_id)
        if status_raw == VisitValidationStatus.rejected.value:
            visit_data.reason = str(row[reason_col_index] or "").strip()
        if justification_col_index > 0:
            visit_data.justification = (
                str(row[justification_col_index]) if row[justification_col_index] is not None else None
            )
        data_by_visit_id[visit_id] = visit_data

    if invalid_status_visits:
        message = ngettext(
            "%(count)d row has an invalid status: %(ids)s. Status must be one of: %(values)s.",
            "%(count)d rows have an invalid status: %(ids)s. Status must be one of: %(values)s.",
            len(invalid_status_visits),
        ) % {
            "count": len(invalid_status_visits),
            "ids": format_visit_ids(invalid_status_visits),
            "values": ", ".join(VisitValidationStatus.values),
        }
        raise ImportException(message)
    return data_by_visit_id


def get_imported_dataset(file, file_format):
    if file_format == "csv":
        file = codecs.iterdecode(file, "utf-8-sig")
    try:
        return Dataset().load(file, format=file_format)
    # Rows of different lengths, a CSV that is not UTF-8 or is malformed, or an XLSX that is not a
    # spreadsheet: not a zip at all (BadZipFile), or a zip without a workbook in it (KeyError).
    except (TablibException, UnicodeDecodeError, csv.Error, BadZipFile, KeyError, InvalidFileException) as e:
        raise ImportException(
            gettext(
                "The file could not be read. Check that it is a CSV (UTF-8) or XLSX file "
                "with the same columns in every row."
            )
        ) from e


def _get_header_index(headers: list[str], col_name: str, required=True) -> int:
    try:
        return headers.index(col_name)
    except ValueError:
        if not required:
            return -1
        raise ImportException(f"Missing required column(s): '{col_name}'")


def bulk_update_payments(opportunity_id: int, headers: list[str], rows: list[list]):
    """Import payment rows, writing nothing at all unless every row in the file is payable."""
    opportunity = Opportunity.objects.get(id=opportunity_id)
    columns = _payment_column_indexes([header.lower() for header in headers])

    exchange_rate_today = get_exchange_rate(opportunity.currency_code)
    payments_by_user, accesses = _validate_payment_rows(opportunity, columns, rows)
    exchange_rates = _exchange_rates_by_payment_date(opportunity, payments_by_user, exchange_rate_today)
    return _create_payments(opportunity, payments_by_user, accesses, exchange_rates)


def _payment_column_indexes(headers: list[str]) -> dict[str, int]:
    column_to_index = {column: headers.index(column) for column in PAYMENT_COLS if column in headers}
    if not column_to_index:
        raise ImportException("The uploaded file did not contain any headers")

    missing = [column for column in PAYMENT_COLS if column not in column_to_index]
    if missing:
        listed = ", ".join(f"'{column}'" for column in missing)
        raise ImportException(f"Missing required column(s): {listed}")
    return column_to_index


def _validate_payment_rows(opportunity, columns, rows):
    """Check every row and raise if any of them cannot be paid.

    Returns the (row number, payment) pairs grouped by username, together with the
    OpportunityAccess each of those usernames resolves to so the write need not look them up again.
    A row that failed to parse is kept with a payment of None until the raise, so that its username
    is checked too rather than only surfacing on the next upload.
    """
    username_col_index = columns[USERNAME_COL]
    amount_col_index = columns[AMOUNT_COL]
    payment_date_col_index = columns[PAYMENT_DATE_COL]
    payment_method_col_index = columns[PAYMENT_METHOD_COL]
    payment_operator_col_index = columns[PAYMENT_OPERATOR_COL]

    errors_by_reason = defaultdict(list)
    payments_by_user = defaultdict(list)

    for row_number, row in enumerate(rows, start=FIRST_DATA_ROW_NUMBER):
        row = list(row)
        username = str(row[username_col_index] or "").strip()
        try:
            payment = _parse_payment_row(
                username=username,
                amount_raw=row[amount_col_index],
                payment_date_raw=row[payment_date_col_index],
                payment_method=row[payment_method_col_index],
                payment_operator=row[payment_operator_col_index],
            )
        except RowDataError as e:
            for reason in e.reasons:
                errors_by_reason[reason].append(row_number)
            if username:
                payments_by_user[username].append((row_number, None))
            continue
        if payment is None:
            continue
        payments_by_user[payment.pop("username")].append((row_number, payment))

    accesses = {
        access.user.username: access
        for access in OpportunityAccess.objects.filter(
            user__username__in=payments_by_user, opportunity=opportunity
        ).select_related("user")
    }
    _add_unpayable_row_errors(opportunity, payments_by_user, accesses, errors_by_reason)

    if errors_by_reason:
        count = len(set(chain.from_iterable(errors_by_reason.values())))
        summary = ngettext("%(count)d row has errors", "%(count)d rows have errors", count) % {"count": count}
        raise ImportException(summary, errors=dict(errors_by_reason))

    return payments_by_user, accesses


def _parse_payment_row(username, amount_raw, payment_date_raw, payment_method, payment_operator):
    """The payment described by one row, or None when the row has no amount at all.

    An amount of zero is a payment of zero rather than a row to skip, so only a blank
    amount means there is nothing to pay.

    Raises RowDataError listing every problem with the row rather than stopping at the first.
    """
    is_amount_blank = amount_raw is None or (isinstance(amount_raw, str) and not amount_raw.strip())
    if is_amount_blank:
        return None

    error_reasons = []
    if not username:
        error_reasons.append("Username is required")

    try:
        amount = Decimal(str(amount_raw).strip())
    except InvalidOperation:
        error_reasons.append("Payment amount must be a number")
    else:
        if amount < 0:
            error_reasons.append("Payment amount cannot be negative")

    payment_date = None
    if payment_date_raw:
        if isinstance(payment_date_raw, datetime.datetime):
            payment_date = payment_date_raw.date()
        else:
            try:
                payment_date = datetime.datetime.strptime(payment_date_raw, "%Y-%m-%d").date()
            except ValueError:
                error_reasons.append("Payment date must be in YYYY-MM-DD format")

    if error_reasons:
        raise RowDataError(*error_reasons)

    return {
        "username": username,
        "amount": amount,
        "payment_date": payment_date,
        "payment_method": payment_method,
        "payment_operator": payment_operator,
    }


def _add_unpayable_row_errors(opportunity, payments_by_user, accesses, errors_by_reason):
    """Record a row error for every row whose username cannot be paid, or that repeats a payment."""
    for username, numbered_payments in payments_by_user.items():
        access = accesses.get(username)
        if access is None:
            unpayable_reason = "Username was not found in this opportunity"
        elif access.suspended:
            unpayable_reason = "Worker is suspended"
        else:
            continue
        errors_by_reason[unpayable_reason].extend(row_number for row_number, _ in numbered_payments)

    last_payments = _last_payment_by_username(opportunity, payments_by_user)
    for username, numbered_payments in payments_by_user.items():
        last_payment = last_payments.get(username)
        if not last_payment:
            continue

        for row_number, payment in numbered_payments:
            if payment is None:  # The row failed to parse, so there is nothing to compare.
                continue
            date_paid = payment["payment_date"] or datetime.date.today()
            if last_payment.amount == payment["amount"] and last_payment.date_paid.date() == date_paid:
                reason = "A payment for this user with the same amount and date already exists"
                errors_by_reason[reason].append(row_number)


def _last_payment_by_username(opportunity, usernames) -> dict[str, Payment]:
    """The most recently created payment for each of these usernames, in a single query."""
    payments = (
        Payment.objects.filter(
            opportunity_access__opportunity=opportunity,
            opportunity_access__user__username__in=usernames,
        )
        .select_related("opportunity_access__user")
        .order_by("opportunity_access__user__username", "-created_at")
        .distinct("opportunity_access__user__username")
    )
    return {payment.opportunity_access.user.username: payment for payment in payments}


def _exchange_rates_by_payment_date(opportunity, payments_by_user, exchange_rate_today):
    """One rate lookup per distinct payment date, resolved before anything is written so that a
    missing rate cannot abort the import half way through. None keys the rows that carried no date.
    """
    dates = {payment["payment_date"] for rows in payments_by_user.values() for _, payment in rows}
    rates = {date: get_exchange_rate(opportunity.currency_code, date) for date in dates if date}
    rates[None] = exchange_rate_today
    return rates


def _create_payments(opportunity, payments_by_user, accesses, exchange_rates):
    """Write the validated rows. Only ever called once the whole file is known to be payable."""
    payments = []
    for username, numbered_payments in payments_by_user.items():
        access = accesses[username]
        for _row_number, payment_row in numbered_payments:
            amount = payment_row["amount"]
            payment_date = payment_row["payment_date"]
            payment = Payment(
                opportunity_access=access,
                amount=amount,
                amount_usd=amount / exchange_rates[payment_date],
                payment_method=payment_row["payment_method"],
                payment_operator=payment_row["payment_operator"],
            )
            if payment_date:
                payment.date_paid = payment_date
            payments.append(payment)

    with transaction.atomic():
        Payment.objects.bulk_create(payments)
        for username in payments_by_user:
            update_work_payment_date(accesses[username])

    transaction.on_commit(
        partial(send_payment_notification.delay, opportunity.id, [payment.pk for payment in payments])
    )

    return PaymentImportStatus(set(payments_by_user))


def get_exchange_rate(currency_code, date=None):
    # date should be a date object or None for latest rate

    if currency_code is None:
        raise ImportException("Opportunity must have specified currency to import payments")

    currency_code = currency_code.upper()

    if currency_code == "USD":
        return 1

    rate_date = date or now().date()
    rate = None

    rate = ExchangeRate.latest_exchange_rate(currency_code=currency_code, date=rate_date).rate
    if not rate:
        raise ImportException("Rate not found for opportunity currency")

    return rate


class ReviewVisitRowData:
    def __init__(self, row_number: int, row: list[str], headers: list[str]):
        self.row = row
        self.row_number = row_number
        self.headers = headers
        self.visit_id = self._get_visit_id()
        self.review_status = self._get_review_status()

    def _get_visit_id(self):
        index = _get_header_index(self.headers, VISIT_ID_COL)
        visit_id = self.row[index].strip() if index < len(self.row) and self.row[index] else None

        if not visit_id:
            raise ImportException(f"Missing visit ID in the dataset at row {self.row_number}.")

        return visit_id

    def _get_review_status(self):
        index = _get_header_index(self.headers, REVIEW_STATUS_COL)
        status = self.row[index].strip() if index < len(self.row) and self.row[index] else None

        if not status:
            raise ImportException(f"Missing review status in the dataset at row {self.row_number}.")

        for choice, label in VisitReviewStatus.choices:
            if choice.lower() == status.lower() or label.lower() == status.lower():
                return choice

        raise ImportException(
            f"Invalid review status '{status}' at row {self.row_number}. Allowed values: {VisitReviewStatus.values}"
        )


def bulk_update_visit_review_status(opportunity: Opportunity, file: UploadedFile) -> VisitImportStatus:
    file_format = get_file_extension(file)

    if file_format not in ("csv", "xlsx"):
        raise ImportException(f"Invalid file format. Only 'CSV' and 'XLSX' are supported. Got {file_format}")

    imported_data = get_imported_dataset(file, file_format)
    return _bulk_update_visit_review_status(opportunity, imported_data)


def _bulk_update_visit_review_status(opportunity: Opportunity, dataset: Dataset):
    headers = [header.lower() if header else header for header in dataset.headers or []]
    if not headers:
        raise ImportException("The uploaded file did not contain any headers")

    visit_data = {
        data.visit_id: data.review_status
        for row_number, row in enumerate(dataset, start=2)  # row 1 is of headers
        if any(row) and (data := ReviewVisitRowData(row_number, row, headers))
    }

    if not visit_data:
        return VisitImportStatus(set(), set(), set())

    visit_ids = set(visit_data.keys())
    existing_visits = UserVisit.objects.filter(xform_id__in=visit_ids, review_created_on__isnull=False).only(
        "id", "xform_id", "review_status", "user_id"
    )

    to_update = []
    user_ids = set()
    updated_visit_ids = set()
    locked_visit_ids = set()
    review_status_modified_date = now()
    with transaction.atomic():
        for visit in existing_visits:
            new_status = visit_data.get(visit.xform_id)
            if visit.review_status == VisitReviewStatus.agree.value:
                locked_visit_ids.add(visit.xform_id)
                continue

            if new_status and visit.review_status != new_status:
                visit.review_status = new_status
                visit.review_status_modified_date = review_status_modified_date
                to_update.append(visit)
                updated_visit_ids.add(visit.xform_id)
                user_ids.add(visit.user_id)

        if to_update:
            UserVisit.objects.bulk_update(to_update, fields=["review_status", "review_status_modified_date"])

    if user_ids:
        bulk_update_payment_accrued.delay(opportunity.id, list(user_ids))

    missing_visits = visit_ids - {visit.xform_id for visit in existing_visits}

    return VisitImportStatus(updated_visit_ids, missing_visits, locked_visit_ids)
