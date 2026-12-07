from unittest.mock import patch

import pytest

from commcare_connect.opportunity.models import (
    InvoiceStatus,
)
from commcare_connect.opportunity.tests.factories import (
    OpportunityFactory,
    PaymentInvoiceFactory,
)
from commcare_connect.program.tasks import (
    send_pm_invoice_review_reminder,
)
from commcare_connect.program.tests.factories import ProgramFactory
from commcare_connect.users.tests.factories import (
    OrganizationFactory,
    ProgramManagerOrgWithUsersFactory,
)


@pytest.mark.django_db
@patch("commcare_connect.program.tasks.send_mail_async")
class TestSendPmInvoiceReviewReminder:
    def _make_invoice(self, pm_org, status, is_test=False):
        nm_org = OrganizationFactory()
        program = ProgramFactory(organization=pm_org)
        opp = OpportunityFactory(
            organization=nm_org,
            program=program,
            is_test=is_test,
        )
        return PaymentInvoiceFactory(
            opportunity=opp,
            status=status,
        )

    @pytest.mark.parametrize(
        "status,is_test,expected_sent",
        [
            # actionable statuses
            (InvoiceStatus.PENDING_PM_REVIEW, False, True),
            (InvoiceStatus.READY_TO_PAY, False, True),
            # non-actionable statuses
            (InvoiceStatus.PENDING_NM_REVIEW, False, False),
            (InvoiceStatus.CANCELLED_BY_NM, False, False),
            (InvoiceStatus.REJECTED_BY_PM, False, False),
            (InvoiceStatus.PAID, False, False),
            (InvoiceStatus.ARCHIVED, False, False),
            # test opportunities
            (InvoiceStatus.PENDING_PM_REVIEW, True, False),
        ],
    )
    def test_send_behavior(self, send_mock, status, is_test, expected_sent):
        pm_org = ProgramManagerOrgWithUsersFactory()
        self._make_invoice(pm_org, status, is_test=is_test)

        send_pm_invoice_review_reminder()

        if expected_sent:
            send_mock.delay.assert_called_once()
        else:
            send_mock.delay.assert_not_called()

    def test_groups_multiple_invoices_into_one_email_per_pm_org(self, send_mock):
        pm_org = ProgramManagerOrgWithUsersFactory()
        self._make_invoice(pm_org, InvoiceStatus.PENDING_PM_REVIEW)
        self._make_invoice(pm_org, InvoiceStatus.READY_TO_PAY)

        send_pm_invoice_review_reminder()

        send_mock.delay.assert_called_once()

    def test_sends_separate_emails_per_pm_org(self, send_mock):
        pm_org_1 = ProgramManagerOrgWithUsersFactory()
        pm_org_2 = ProgramManagerOrgWithUsersFactory()
        self._make_invoice(pm_org_1, InvoiceStatus.PENDING_PM_REVIEW)
        self._make_invoice(pm_org_2, InvoiceStatus.READY_TO_PAY)

        send_pm_invoice_review_reminder()

        assert send_mock.delay.call_count == 2
