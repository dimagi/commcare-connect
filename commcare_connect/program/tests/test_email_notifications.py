import datetime
from unittest.mock import patch

import pytest

from commcare_connect.opportunity.tests.factories import (
    OpportunityFactory,
)
from commcare_connect.program.models import ProgramApplicationStatus
from commcare_connect.program.tasks import (
    send_opportunity_created_email,
    send_opportunity_expiry_reminder_emails,
    send_program_invite_applied_email,
    send_program_invite_email,
)
from commcare_connect.program.tests.factories import ProgramApplicationFactory, ProgramFactory
from commcare_connect.users.tests.factories import ProgramManagerOrgWithUsersFactory


@pytest.mark.django_db
@patch("commcare_connect.program.tasks.send_mail_async.delay")
def test_send_program_invite_applied_notification(mock_send_mail):
    pm_org = ProgramManagerOrgWithUsersFactory()
    program_application = ProgramApplicationFactory(
        status=ProgramApplicationStatus.APPLIED,
    )
    # Override the program's organization to be our PM org
    program_application.program.organization = pm_org
    program_application.program.save()

    send_program_invite_applied_email(program_application.id)

    assert mock_send_mail.called
    call_kwargs = mock_send_mail.call_args[1]
    for membership in pm_org.memberships.all():
        assert membership.user.email in call_kwargs["recipient_list"]


@pytest.mark.django_db
@patch("commcare_connect.program.tasks.send_mail_async.delay")
def test_send_program_invited_notification(mock_send_mail):
    pm_org = ProgramManagerOrgWithUsersFactory()
    nm_org = ProgramManagerOrgWithUsersFactory()
    program_application = ProgramApplicationFactory(
        status=ProgramApplicationStatus.INVITED,
    )
    # Override the program's and application organization to be our PM org and NM org respectively
    program_application.program.organization = pm_org
    program_application.program.save()
    program_application.organization = nm_org
    program_application.save()

    send_program_invite_email(program_application.id)

    assert mock_send_mail.called
    call_kwargs = mock_send_mail.call_args[1]
    for membership in program_application.organization.memberships.all():
        assert membership.user.email in call_kwargs["recipient_list"]


@pytest.mark.django_db
@patch("commcare_connect.program.tasks.send_mail_async.delay")
def test_send_opportunity_created_notification(mock_send_mail):
    nm_org = ProgramManagerOrgWithUsersFactory()
    pm_opportunity = OpportunityFactory(
        organization=nm_org,
    )

    send_opportunity_created_email(pm_opportunity.id)

    assert mock_send_mail.called
    call_kwargs = mock_send_mail.call_args[1]
    for membership in nm_org.memberships.all():
        assert membership.user.email in call_kwargs["recipient_list"]


@pytest.mark.django_db
@patch("commcare_connect.program.tasks.send_mail_async")
class TestOpportunityExpiryReminderEmails:
    @pytest.mark.parametrize("days_left", [7, 3])
    def test_sends_reminder_before_end_date(self, mock_send_mail, days_left):
        pm_org = ProgramManagerOrgWithUsersFactory()
        program = ProgramFactory(organization=pm_org)
        OpportunityFactory(
            program=program,
            end_date=datetime.date.today() + datetime.timedelta(days=days_left),
            active=True,
        )

        send_opportunity_expiry_reminder_emails(days_left)

        assert mock_send_mail.delay.called
        call_kwargs = mock_send_mail.delay.call_args[1]
        expected_date = (datetime.date.today() + datetime.timedelta(days=days_left)).strftime("%d %b %Y")
        assert expected_date in call_kwargs["subject"]
        for email in pm_org.get_member_emails():
            assert email in call_kwargs["recipient_list"]

    def test_no_email_sent_for_non_expiring_opportunity(self, mock_send_mail):
        pm_org = ProgramManagerOrgWithUsersFactory()
        program = ProgramFactory(organization=pm_org)
        OpportunityFactory(
            program=program,
            end_date=datetime.date.today() + datetime.timedelta(days=10),
            active=True,
        )

        send_opportunity_expiry_reminder_emails(7)

        assert not mock_send_mail.delay.called

    def test_no_email_sent_when_no_pm_members(self, mock_send_mail):
        pm_org = ProgramManagerOrgWithUsersFactory()
        pm_org.memberships.all().delete()
        program = ProgramFactory(organization=pm_org)
        OpportunityFactory(
            program=program,
            end_date=datetime.date.today() + datetime.timedelta(days=7),
            active=True,
        )

        send_opportunity_expiry_reminder_emails(7)

        assert not mock_send_mail.delay.called

    def test_groups_multiple_opportunities_per_pm_org(self, mock_send_mail):
        pm_org = ProgramManagerOrgWithUsersFactory()
        program = ProgramFactory(organization=pm_org)
        target_date = datetime.date.today() + datetime.timedelta(days=7)
        OpportunityFactory(program=program, end_date=target_date, active=True)
        OpportunityFactory(program=program, end_date=target_date, active=True)

        send_opportunity_expiry_reminder_emails(7)

        assert mock_send_mail.delay.call_count == 1
