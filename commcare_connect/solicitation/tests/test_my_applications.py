import datetime
from urllib.parse import urlencode

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse
from django.utils.timezone import now

from commcare_connect.solicitation.models import (
    Solicitation,
    SolicitationApplication,
    SolicitationApplicationAnswer,
    SolicitationQuestion,
)
from commcare_connect.solicitation.services import ApplicationNotWithdrawable, withdraw_application
from commcare_connect.solicitation.tests.factories import SolicitationApplicationFactory, SolicitationQuestionFactory
from commcare_connect.users.tests.factories import MembershipFactory

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("solicitations_on")]

Status = SolicitationApplication.Status


@pytest.fixture
def member_client(client, org_user_member):
    client.force_login(org_user_member)
    return client


@pytest.fixture
def admin_client(client, org_user_admin):
    client.force_login(org_user_admin)
    return client


def list_url(organization, **params):
    url = reverse("my_applications:list", args=[organization.slug])
    return f"{url}?{urlencode(params)}" if params else url


def listed(client, url):
    """The applications the list at `url` shows, in order."""
    return [row.record for row in client.get(url).context["table"].page.object_list]


def detail_url(application):
    return reverse("my_applications:detail", args=[application.organization.slug, application.application_id])


def detail_page(client, application):
    """The application page's HTML, as `client` sees it."""
    return client.get(detail_url(application)).content.decode()


def withdraw_url(application):
    return reverse("my_applications:withdraw", args=[application.organization.slug, application.application_id])


def answer_file_url(answer):
    application = answer.application
    return reverse(
        "my_applications:answer_file", args=[application.organization.slug, application.application_id, answer.pk]
    )


def file_answer(organization):
    application = SolicitationApplicationFactory(organization=organization, status=Status.SUBMITTED)
    question = SolicitationQuestionFactory(
        solicitation=application.solicitation, question_type=SolicitationQuestion.QuestionType.FILE
    )
    return SolicitationApplicationAnswer.objects.create(
        application=application, question=question, file=SimpleUploadedFile("plan.pdf", b"%PDF")
    )


@pytest.mark.parametrize(
    "status, shortlisted, expected",
    [
        (Status.UNDER_REVIEW, True, "Shortlisted"),
        (Status.UNDER_REVIEW, False, "Under Review"),
        # Shortlisting only shows while the application is still being reviewed.
        (Status.REJECTED, True, "Rejected"),
    ],
)
def test_applicant_status_shows_shortlisting_under_review(status, shortlisted, expected):
    application = SolicitationApplicationFactory.build(status=status, shortlisted=shortlisted)

    assert str(application.applicant_status) == expected


def test_application_link_goes_to_the_application_page(organization):
    application = SolicitationApplicationFactory(organization=organization)

    assert application.applicant_url == detail_url(application)


@pytest.mark.parametrize("status", [Status.SUBMITTED, Status.UNDER_REVIEW])
def test_withdraw_records_who_and_when(organization, user, status):
    application = SolicitationApplicationFactory(organization=organization, status=status, shortlisted=True)

    withdraw_application(application=application, user=user)

    application.refresh_from_db()
    assert application.status == Status.WITHDRAWN
    assert application.withdrawn_date is not None
    assert application.modified_by == user.email


@pytest.mark.parametrize("status", [Status.DRAFT, Status.AWARDED, Status.REJECTED, Status.WITHDRAWN])
def test_unsent_or_decided_applications_cannot_be_withdrawn(organization, user, status):
    application = SolicitationApplicationFactory(organization=organization, status=status)

    assert_withdraw_refused(application=application, user=user, kept_status=status)


def test_withdraw_does_not_overwrite_a_decision_made_meanwhile(organization, user):
    application = SolicitationApplicationFactory(organization=organization, status=Status.UNDER_REVIEW)
    # The PM rejects it after this copy was loaded.
    SolicitationApplication.objects.filter(pk=application.pk).update(status=Status.REJECTED)

    assert_withdraw_refused(application=application, user=user, kept_status=Status.REJECTED)


def assert_withdraw_refused(*, application, user, kept_status):
    with pytest.raises(ApplicationNotWithdrawable):
        withdraw_application(application=application, user=user)

    application.refresh_from_db()
    assert application.status == kept_status
    assert application.withdrawn_date is None


def test_list_shows_the_organizations_applications_drafts_first(admin_client, organization):
    submitted_at = now()
    older = SolicitationApplicationFactory(
        organization=organization,
        status=Status.SUBMITTED,
        submitted_date=submitted_at - datetime.timedelta(days=1),
    )
    newer = SolicitationApplicationFactory(
        organization=organization, status=Status.SUBMITTED, submitted_date=submitted_at
    )
    draft = SolicitationApplicationFactory(organization=organization)
    SolicitationApplicationFactory(status=Status.SUBMITTED)

    assert listed(admin_client, list_url(organization)) == [draft, newer, older]


def test_list_follows_the_organization_in_the_url(admin_client, org_user_admin, organization):
    other_org = MembershipFactory(user=org_user_admin).organization
    other = SolicitationApplicationFactory(organization=other_org)
    SolicitationApplicationFactory(organization=organization)

    assert listed(admin_client, list_url(other_org)) == [other]


def test_list_filters_by_type(admin_client, organization):
    rfp = SolicitationApplicationFactory(organization=organization, solicitation__type=Solicitation.Type.RFP)
    SolicitationApplicationFactory(organization=organization, solicitation__type=Solicitation.Type.EOI)

    assert listed(admin_client, list_url(organization, type=Solicitation.Type.RFP)) == [rfp]


def test_list_links_each_application_to_its_page(admin_client, organization):
    application = SolicitationApplicationFactory(organization=organization)

    assert detail_url(application) in admin_client.get(list_url(organization)).content.decode()


def test_list_is_only_for_admins_of_the_organization(member_client, organization):
    SolicitationApplicationFactory(organization=organization)

    assert member_client.get(list_url(organization)).status_code == 404
    assert member_client.get(list_url(SolicitationApplicationFactory().organization)).status_code == 404


@pytest.mark.parametrize(
    "role, has_applied, shown",
    [("admin", True, True), ("admin", False, False), ("member", True, False)],
)
def test_sidebar_links_to_the_list_for_admins_once_the_organization_has_applied(
    client, organization, role, has_applied, shown
):
    client.force_login(organization.memberships.get(role=role).user)
    if has_applied:
        SolicitationApplicationFactory(organization=organization)

    content = client.get(reverse("opportunity:list", args=[organization.slug])).content.decode()

    assert (list_url(organization) in content) is shown


def test_page_breadcrumb_links_to_the_list(admin_client, organization):
    application = SolicitationApplicationFactory(organization=organization)

    assert f'href="{list_url(organization)}"' in detail_page(admin_client, application)


def test_page_shows_status_and_answers(admin_client, organization):
    application = SolicitationApplicationFactory(
        organization=organization, status=Status.SUBMITTED, submitted_date=now()
    )
    answered = SolicitationQuestionFactory(solicitation=application.solicitation, text="Describe your team")
    SolicitationQuestionFactory(solicitation=application.solicitation, text="Team size")
    SolicitationApplicationAnswer.objects.create(application=application, question=answered, answer="Ten nurses")

    response = admin_client.get(detail_url(application))

    content = response.content.decode()
    assert response.status_code == 200
    assert "Submitted" in content
    assert "Ten nurses" in content
    assert "Not answered" in content


def test_page_shows_the_withdrawal_date(admin_client, organization):
    application = SolicitationApplicationFactory(
        organization=organization, status=Status.WITHDRAWN, submitted_date=now(), withdrawn_date=now()
    )

    content = detail_page(admin_client, application)

    assert "Withdrawn" in content
    assert application.withdrawn_date.strftime("%-d %b %Y") in content


@pytest.mark.parametrize(
    "page",
    [lambda client, application: client.get(list_url(application.organization)).content.decode(), detail_page],
    ids=["list", "detail"],
)
@pytest.mark.parametrize(
    "status, badge_class",
    [
        (Status.DRAFT, "badge-amber"),
        (Status.SUBMITTED, "positive-light"),
        (Status.UNDER_REVIEW, "badge-indigo"),
        (Status.AWARDED, "positive-light"),
        (Status.REJECTED, "negative-light"),
        (Status.WITHDRAWN, "negative-light"),
    ],
)
def test_status_badge_is_coloured_by_status(admin_client, organization, page, status, badge_class):
    application = SolicitationApplicationFactory(organization=organization, status=status)

    content = page(admin_client, application)

    assert f'<span class="badge badge-sm {badge_class}">{application.get_status_display()}</span>' in content


def test_applicant_sees_shortlisted_but_the_poster_sees_the_stored_status(
    admin_client, organization, program_manager_org, program_manager_org_user_admin
):
    application = SolicitationApplicationFactory(
        organization=organization,
        status=Status.UNDER_REVIEW,
        shortlisted=True,
        solicitation__organization=program_manager_org,
    )
    # Its own client, since admin_client is logged in as the applicant.
    poster_client = Client()
    poster_client.force_login(program_manager_org_user_admin)

    applicant_page = detail_page(admin_client, application)
    poster_page = poster_client.get(reverse("received_applications:list", args=[program_manager_org.slug]))

    assert '<span class="badge badge-sm badge-indigo">Shortlisted</span>' in applicant_page
    assert '<span class="badge badge-sm badge-indigo">Under Review</span>' in poster_page.content.decode()


def test_page_of_another_organizations_application_is_not_found(admin_client):
    assert admin_client.get(detail_url(SolicitationApplicationFactory())).status_code == 404


def test_page_needs_membership_of_the_organization(client, user, organization):
    client.force_login(user)
    application = SolicitationApplicationFactory(organization=organization)

    assert client.get(detail_url(application)).status_code == 404


def test_admin_withdraws_from_the_page(admin_client, org_user_admin, organization):
    application = SolicitationApplicationFactory(organization=organization, status=Status.SUBMITTED)

    response = admin_client.post(withdraw_url(application))

    application.refresh_from_db()
    assert response.url == detail_url(application)
    assert application.status == Status.WITHDRAWN
    assert application.modified_by == org_user_admin.email


def test_withdraw_is_allowed_after_the_deadline(admin_client, organization):
    application = SolicitationApplicationFactory(
        organization=organization, status=Status.SUBMITTED, solicitation__status=Solicitation.Status.CLOSED
    )

    admin_client.post(withdraw_url(application))

    application.refresh_from_db()
    assert application.status == Status.WITHDRAWN


def test_withdrawing_a_decided_application_is_refused(admin_client, organization):
    application = SolicitationApplicationFactory(organization=organization, status=Status.AWARDED)

    assert admin_client.post(withdraw_url(application)).status_code == 400
    application.refresh_from_db()
    assert application.status == Status.AWARDED


def test_members_cannot_open_or_withdraw_the_application(member_client, organization):
    answer = file_answer(organization)
    application = answer.application

    assert member_client.get(detail_url(application)).status_code == 404
    assert member_client.get(answer_file_url(answer)).status_code == 404
    assert member_client.post(withdraw_url(application)).status_code == 404
    application.refresh_from_db()
    assert application.status == Status.SUBMITTED


def test_cannot_withdraw_another_organizations_application(admin_client):
    application = SolicitationApplicationFactory(status=Status.SUBMITTED)

    assert admin_client.post(withdraw_url(application)).status_code == 404
    application.refresh_from_db()
    assert application.status == Status.SUBMITTED


@pytest.mark.parametrize(
    "status, shown",
    [
        (Status.SUBMITTED, True),
        (Status.UNDER_REVIEW, True),
        (Status.AWARDED, False),
        (Status.DRAFT, False),
    ],
)
def test_withdraw_button_is_for_withdrawable_applications(admin_client, organization, status, shown):
    application = SolicitationApplicationFactory(organization=organization, status=status)

    content = detail_page(admin_client, application)

    assert (withdraw_url(application) in content) is shown


@pytest.mark.parametrize(
    "solicitation_status, shown", [(Solicitation.Status.ACTIVE, True), (Solicitation.Status.CLOSED, False)]
)
def test_continue_editing_shows_while_the_solicitation_is_open(admin_client, organization, solicitation_status, shown):
    application = SolicitationApplicationFactory(
        organization=organization, status=Status.DRAFT, solicitation__status=solicitation_status
    )

    content = detail_page(admin_client, application)

    assert ("Continue editing" in content) is shown


def test_answer_file_downloads_for_admins(admin_client, organization):
    answer = file_answer(organization)

    page = detail_page(admin_client, answer.application)
    response = admin_client.get(answer_file_url(answer))

    assert answer_file_url(answer) in page
    assert b"".join(response.streaming_content) == b"%PDF"
    assert f'filename="{answer.file_name}"' in response["Content-Disposition"]


def test_answer_file_is_not_found_for_other_organizations(admin_client):
    answer = file_answer(SolicitationApplicationFactory().organization)

    assert admin_client.get(answer_file_url(answer)).status_code == 404


def test_answer_without_a_file_is_not_found(admin_client, organization):
    application = SolicitationApplicationFactory(organization=organization, status=Status.SUBMITTED)
    question = SolicitationQuestionFactory(solicitation=application.solicitation)
    answer = SolicitationApplicationAnswer.objects.create(application=application, question=question, answer="Hi")

    assert admin_client.get(answer_file_url(answer)).status_code == 404
