import re
from unittest.mock import patch

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils.timezone import now

from commcare_connect.organization.models import Organization
from commcare_connect.solicitation.forms import (
    ApplicationAnswersForm,
    answer_field_name,
    validate_answer_file_size,
)
from commcare_connect.solicitation.models import (
    Solicitation,
    SolicitationApplication,
    SolicitationApplicationAnswer,
    SolicitationQuestion,
    answer_file_path,
)
from commcare_connect.solicitation.services import ApplicationNotEditable, save_application
from commcare_connect.solicitation.tasks import send_application_submitted_email
from commcare_connect.solicitation.tests.factories import (
    SolicitationApplicationFactory,
    SolicitationFactory,
    SolicitationInvitationFactory,
    SolicitationQuestionFactory,
)
from commcare_connect.solicitation.tests.helpers import work_in
from commcare_connect.solicitation.views.apply import APPLYING_AS_FIELD
from commcare_connect.users.tests.factories import MembershipFactory, OrganizationFactory

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("solicitations_on")]

QuestionType = SolicitationQuestion.QuestionType


@pytest.fixture(autouse=True)
def submitted_email():
    # Tests don't run a Celery broker; the email itself is tested by calling the task directly.
    with patch("commcare_connect.solicitation.services.send_application_submitted_email") as task:
        yield task


@pytest.fixture
def solicitation():
    return SolicitationFactory(status=Solicitation.Status.ACTIVE, public=True, title="Malaria outreach")


@pytest.fixture
def admin_org(user):
    return MembershipFactory(user=user, role="admin").organization


@pytest.fixture
def applicant(client, user, admin_org):
    client.force_login(user)
    return client


def question(solicitation, question_type=QuestionType.TEXT, **kwargs):
    return SolicitationQuestionFactory(solicitation=solicitation, question_type=question_type, **kwargs)


def file_answer(upload, *, name="plan.pdf", action="save"):
    """Form data that uploads ``name`` as the answer to the ``upload`` question and saves or submits."""
    return {answer_field_name(upload): SimpleUploadedFile(name, b"%PDF"), action: ""}


def post_answers(client, *, solicitation, organization, data):
    """Posts the Apply form as loaded for ``organization``, which must be the user's current organization."""
    return client.post(solicitation.apply_url(), {APPLYING_AS_FIELD: organization.slug} | data)


def post_application(client, *, solicitation, organization, data):
    """Posts the Apply form as ``organization``, checks it redirected, and returns the saved application."""
    response = post_answers(client, solicitation=solicitation, organization=organization, data=data)
    assert response.status_code == 302
    return SolicitationApplication.objects.get(solicitation=solicitation, organization=organization)


def test_logged_out_visitor_is_sent_to_log_in(client, solicitation):
    response = client.get(solicitation.apply_url())

    assert response.status_code == 302
    assert response.url.startswith(reverse("account_login"))
    assert "next=" in response.url


def test_detail_page_links_to_apply(client, solicitation):
    content = client.get(reverse("marketplace:detail", args=[solicitation.solicitation_id])).content.decode()

    assert solicitation.apply_url() in content


@pytest.mark.parametrize(
    "role, posting_org, status_code, can_apply",
    [("admin", False, 200, True), ("member", False, 404, False), ("admin", True, 200, False)],
)
def test_only_admins_of_other_orgs_can_apply_as_them(
    client, user, solicitation, role, posting_org, status_code, can_apply
):
    organization = solicitation.organization if posting_org else OrganizationFactory()
    MembershipFactory(user=user, organization=organization, role=role)
    client.force_login(user)

    response = client.get(solicitation.apply_url())

    assert response.status_code == status_code
    if status_code == 200:
        assert ("form" in response.context) is can_apply
        assert (response.context["cannot_apply_reason"] is None) is can_apply


def test_members_who_are_not_admins_cannot_post(client, user, solicitation):
    organization = MembershipFactory(user=user, role="member").organization
    client.force_login(user)

    response = post_answers(client, solicitation=solicitation, organization=organization, data={"submit": ""})

    assert response.status_code == 404
    assert not SolicitationApplication.objects.exists()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"status": Solicitation.Status.DRAFT, "public": True},
        {"scheduled": True, "public": True},
        {"status": Solicitation.Status.ACTIVE, "public": False},
    ],
)
def test_draft_or_uninvited_private_solicitation_is_not_found(applicant, kwargs):
    solicitation = SolicitationFactory(**kwargs)

    assert applicant.get(solicitation.apply_url()).status_code == 404


@pytest.mark.parametrize(
    "status, heading, other_heading",
    [
        (Solicitation.Status.CLOSED, "This solicitation has closed", "This solicitation was cancelled"),
        (Solicitation.Status.CANCELLED, "This solicitation was cancelled", "This solicitation has closed"),
    ],
)
def test_closed_solicitation_says_it_closed(applicant, status, heading, other_heading):
    solicitation = SolicitationFactory(public=True, status=status)

    response = applicant.get(solicitation.apply_url(), follow=True)

    assert response.status_code == 200
    assert "form" not in response.context
    content = response.content.decode()
    assert heading in content
    assert other_heading not in content


def test_submitting_after_it_closed_says_it_closed(applicant, solicitation, admin_org):
    text = question(solicitation, required=False)
    application = post_application(
        applicant,
        solicitation=solicitation,
        organization=admin_org,
        data={answer_field_name(text): "Draft", "save": ""},
    )
    Solicitation.objects.filter(pk=solicitation.pk).update(status=Solicitation.Status.CLOSED)

    response = post_answers(
        applicant,
        solicitation=solicitation,
        organization=admin_org,
        data={answer_field_name(text): "Changed", "submit": ""},
    )

    assert response.status_code == 200
    assert "This solicitation has closed" in response.content.decode()
    assert response.context["application"] == application
    application.refresh_from_db()
    assert application.status == SolicitationApplication.Status.DRAFT
    assert application.answers.get(question=text).answer == "Draft"


def test_applies_as_the_current_organization(applicant, user, solicitation, admin_org):
    MembershipFactory(user=user, role="admin")
    work_in(applicant, admin_org)

    response = applicant.get(solicitation.apply_url())

    assert response.context["organization"] == admin_org
    assert isinstance(response.context["form"], ApplicationAnswersForm)
    content = response.content.decode()
    assert f'name="{APPLYING_AS_FIELD}" value="{admin_org.slug}"' in content
    assert "Applying as" in content


@pytest.mark.parametrize("switched_to", ["another_applicant", "the_poster"])
def test_switching_organization_in_another_tab_saves_nothing(applicant, user, solicitation, admin_org, switched_to):
    if switched_to == "the_poster":
        # It can't apply to its own solicitation; they are still told why nothing was saved.
        other = MembershipFactory(user=user, role="admin", organization=solicitation.organization).organization
    else:
        other = MembershipFactory(user=user, role="admin").organization
    text = question(solicitation, required=False)
    work_in(applicant, other)

    # The form was loaded for admin_org; the user has since switched to other.
    response = post_answers(
        applicant,
        solicitation=solicitation,
        organization=admin_org,
        data={answer_field_name(text): "Plan", "save": ""},
    )

    assert response.status_code == 302
    assert response.url == solicitation.apply_url()
    page = applicant.get(response.url)
    assert f"you switched to {other.name} in another tab" in page.content.decode()
    assert not SolicitationApplication.objects.exists()


def test_questions_are_numbered_under_a_progress_bar(applicant, solicitation):
    question(solicitation)
    question(solicitation)

    content = applicant.get(solicitation.apply_url(), follow=True).content.decode()

    assert "Question 1" in content
    assert "Question 2" in content
    assert content.count("data-question") == 2
    assert 'x-data="applicationProgress()"' in content


def test_save_draft_keeps_answers_without_requiring_them(applicant, user, solicitation, admin_org):
    answered = question(solicitation, required=True)
    unanswered = question(solicitation, required=True)

    application = post_application(
        applicant,
        solicitation=solicitation,
        organization=admin_org,
        data={answer_field_name(answered): "Our plan", "save": ""},
    )

    assert application.status == SolicitationApplication.Status.DRAFT
    assert application.submitted_date is None
    assert application.submitter_email == user.email
    assert {answer.question_id: answer.answer for answer in application.answers.all()} == {answered.pk: "Our plan"}
    assert not application.answers.filter(question=unanswered).exists()


def test_submit_requires_required_answers(applicant, solicitation, admin_org, submitted_email):
    required = question(solicitation, required=True)
    question(solicitation, required=False)

    response = post_answers(applicant, solicitation=solicitation, organization=admin_org, data={"submit": ""})

    assert response.status_code == 200
    assert list(response.context["form"].errors) == [answer_field_name(required)]
    # Not even a draft: the organization hasn't saved anything yet.
    assert not SolicitationApplication.objects.exists()
    submitted_email.delay_on_commit.assert_not_called()


def test_too_large_file_is_rejected_without_creating_an_application(applicant, solicitation, admin_org):
    upload = question(solicitation, QuestionType.FILE, required=False)

    with patch("commcare_connect.solicitation.forms.MAX_ANSWER_FILE_SIZE_MB", 0):
        response = post_answers(
            applicant,
            solicitation=solicitation,
            organization=admin_org,
            data=file_answer(upload),
        )

    assert list(response.context["form"].errors) == [answer_field_name(upload)]
    assert not SolicitationApplication.objects.exists()


@pytest.mark.parametrize("size_mb, valid", [(25, True), (25.01, False)])
def test_answer_files_are_capped_at_25_mb(size_mb, valid):
    file = SimpleUploadedFile("plan.pdf", b"")
    file.size = int(size_mb * 1024 * 1024)

    if valid:
        validate_answer_file_size(file)
    else:
        with pytest.raises(ValidationError):
            validate_answer_file_size(file)


def test_submit_requires_a_file_when_none_was_uploaded(applicant, solicitation, admin_org):
    upload = question(solicitation, QuestionType.FILE, required=True)

    response = post_answers(applicant, solicitation=solicitation, organization=admin_org, data={"submit": ""})

    assert list(response.context["form"].errors) == [answer_field_name(upload)]


def test_submit_saves_each_answer_type_and_emails_the_submitter(
    applicant, user, solicitation, admin_org, submitted_email
):
    text = question(solicitation)
    number = question(solicitation, QuestionType.NUMBER)
    choice = question(solicitation, QuestionType.CHOICE, choice_options=["North", "South"])
    date = question(solicitation, QuestionType.DATE)
    upload = question(solicitation, QuestionType.FILE)
    data = {
        answer_field_name(text): "Our plan",
        answer_field_name(number): "12.5",
        answer_field_name(choice): "South",
        answer_field_name(date): "2027-01-15",
        answer_field_name(upload): SimpleUploadedFile("plan.pdf", b"%PDF"),
        "submit": "",
    }

    response = post_answers(applicant, solicitation=solicitation, organization=admin_org, data=data)

    application = SolicitationApplication.objects.get(solicitation=solicitation, organization=admin_org)
    assert response.url == application.applicant_url
    assert application.status == SolicitationApplication.Status.SUBMITTED
    assert application.submitted_date is not None
    assert application.submitted_by == user
    answers = {answer.question_id: answer for answer in application.answers.all()}
    assert [answers[q.pk].answer for q in (text, number, choice, date)] == ["Our plan", "12.5", "South", "2027-01-15"]
    assert answers[upload.pk].file.name.endswith(".pdf")
    submitted_email.delay_on_commit.assert_called_once_with(application.pk)


def test_confirmation_email_goes_to_the_submitter_with_a_full_link(mock_send_mail):
    application = SolicitationApplicationFactory(status=SolicitationApplication.Status.SUBMITTED, submitted_date=now())

    send_application_submitted_email(application.pk)

    email = mock_send_mail.delay.call_args.kwargs
    assert mock_send_mail.delay.call_count == 1
    assert email["recipient_list"] == [application.submitter_email]
    assert re.search(rf"https?://[^/\s]+{re.escape(application.applicant_url)}", email["message"])


def test_saved_file_is_kept_when_submitting_without_a_new_one(applicant, solicitation, admin_org):
    upload = question(solicitation, QuestionType.FILE, required=True)
    post_answers(
        applicant,
        solicitation=solicitation,
        organization=admin_org,
        data=file_answer(upload),
    )

    application = post_application(applicant, solicitation=solicitation, organization=admin_org, data={"submit": ""})

    assert application.status == SolicitationApplication.Status.SUBMITTED
    assert application.answers.get(question=upload).file


def test_replacing_a_file_deletes_the_old_one_once_committed(
    applicant, solicitation, admin_org, django_capture_on_commit_callbacks
):
    upload = question(solicitation, QuestionType.FILE, required=False)
    application = post_application(
        applicant,
        solicitation=solicitation,
        organization=admin_org,
        data=file_answer(upload, name="old.pdf"),
    )
    old_file = application.answers.get(question=upload).file
    storage, old_name = old_file.storage, old_file.name

    with django_capture_on_commit_callbacks(execute=True):
        post_application(
            applicant,
            solicitation=solicitation,
            organization=admin_org,
            data=file_answer(upload, name="new.pdf"),
        )

    assert not storage.exists(old_name)
    assert storage.exists(application.answers.get(question=upload).file.name)


def test_draft_answers_come_back_on_the_form(applicant, solicitation, admin_org):
    text = question(solicitation)
    post_answers(
        applicant,
        solicitation=solicitation,
        organization=admin_org,
        data={answer_field_name(text): "Our plan", "save": ""},
    )

    form = applicant.get(solicitation.apply_url()).context["form"]

    assert form[answer_field_name(text)].value() == "Our plan"


def test_clearing_an_answer_removes_it(applicant, solicitation, admin_org):
    text = question(solicitation, required=False)
    post_answers(
        applicant,
        solicitation=solicitation,
        organization=admin_org,
        data={answer_field_name(text): "Our plan", "save": ""},
    )

    post_answers(
        applicant, solicitation=solicitation, organization=admin_org, data={answer_field_name(text): "", "save": ""}
    )

    assert not SolicitationApplication.objects.get(organization=admin_org).answers.exists()


@pytest.mark.parametrize(
    "status", [SolicitationApplication.Status.SUBMITTED, SolicitationApplication.Status.WITHDRAWN]
)
def test_sent_application_cannot_be_changed(applicant, solicitation, admin_org, status):
    application = SolicitationApplicationFactory(solicitation=solicitation, organization=admin_org, status=status)

    page = applicant.get(solicitation.apply_url())
    post = post_answers(applicant, solicitation=solicitation, organization=admin_org, data={"submit": ""})

    assert "form" not in page.context
    # Shown as it now stands, as after a second click on Submit, rather than an error page.
    assert post.url == application.applicant_url


def test_submit_sent_by_another_request_shows_the_application(applicant, solicitation, admin_org):
    def sent_meanwhile(**kwargs):
        raise ApplicationNotEditable(
            SolicitationApplicationFactory(
                solicitation=solicitation, organization=admin_org, status=SolicitationApplication.Status.SUBMITTED
            )
        )

    with patch("commcare_connect.solicitation.views.apply.save_application", side_effect=sent_meanwhile):
        response = post_answers(applicant, solicitation=solicitation, organization=admin_org, data={"submit": ""})

    assert response.url == SolicitationApplication.objects.get(organization=admin_org).applicant_url


@pytest.mark.parametrize(
    "status, heading",
    [(Solicitation.Status.CLOSED, "This solicitation has closed"), (Solicitation.Status.CANCELLED, "was cancelled")],
)
def test_sent_application_is_shown_after_the_solicitation_closes(applicant, admin_org, status, heading):
    solicitation = SolicitationFactory(public=True, status=status)
    SolicitationApplicationFactory(
        solicitation=solicitation,
        organization=admin_org,
        status=SolicitationApplication.Status.SUBMITTED,
        submitted_date=now(),
    )

    content = applicant.get(solicitation.apply_url()).content.decode()

    assert "Submitted on" in content
    assert heading not in content


@pytest.mark.parametrize("solicitation_status", [Solicitation.Status.ACTIVE, Solicitation.Status.CLOSED])
def test_sent_application_shows_its_answers(applicant, admin_org, solicitation_status):
    solicitation = SolicitationFactory(public=True, status=solicitation_status)
    text = question(solicitation, text="Why you?", display_order=1)
    upload = question(solicitation, QuestionType.FILE, text="Budget", display_order=2)
    question(solicitation, text="Anything else?", display_order=3, required=False)
    application = SolicitationApplicationFactory(
        solicitation=solicitation,
        organization=admin_org,
        status=SolicitationApplication.Status.SUBMITTED,
        submitted_date=now(),
    )
    application.answers.create(question=text, answer="We know the area.")
    application.answers.create(question=upload, file=SimpleUploadedFile("budget.pdf", b"%PDF"))

    content = applicant.get(solicitation.apply_url()).content.decode()

    assert "Your answers" in content
    assert "We know the area." in content
    assert "budget" in content
    assert "Not answered" in content
    assert content.index("Why you?") < content.index("Budget") < content.index("Anything else?")


def test_draft_being_edited_does_not_show_read_only_answers(applicant, solicitation, admin_org):
    SolicitationApplicationFactory(solicitation=solicitation, organization=admin_org)

    content = applicant.get(solicitation.apply_url()).content.decode()

    assert "Your answers" not in content


def test_uninvited_organization_is_told_it_cannot_apply_to_a_private_solicitation(applicant, user, admin_org):
    # The user can see the solicitation through another organization, which was invited.
    solicitation = SolicitationFactory(status=Solicitation.Status.ACTIVE, public=False)
    invited = MembershipFactory(user=user, role="member").organization
    SolicitationInvitationFactory(solicitation=solicitation, organization=invited)
    work_in(applicant, admin_org)

    response = applicant.get(solicitation.apply_url())

    assert response.status_code == 200
    assert "wasn't invited" in response.context["cannot_apply_reason"]
    assert "form" not in response.context


def test_invited_organization_applies_to_a_private_solicitation(applicant, admin_org, submitted_email):
    solicitation = SolicitationFactory(status=Solicitation.Status.ACTIVE, public=False)
    SolicitationInvitationFactory(solicitation=solicitation, organization=admin_org)

    application = post_application(applicant, solicitation=solicitation, organization=admin_org, data={"submit": ""})

    assert application.status == SolicitationApplication.Status.SUBMITTED


def test_private_solicitation_takes_only_invited_organizations(admin_org):
    uninvited = OrganizationFactory()
    solicitation = SolicitationFactory(status=Solicitation.Status.ACTIVE, public=False)
    SolicitationInvitationFactory(solicitation=solicitation, organization=admin_org)

    assert solicitation.cannot_apply_reason(admin_org) is None
    assert solicitation.cannot_apply_reason(uninvited) is not None
    assert solicitation.cannot_apply_reason(solicitation.organization) is not None


def test_one_application_per_organization(applicant, solicitation, admin_org, submitted_email):
    post_answers(applicant, solicitation=solicitation, organization=admin_org, data={"save": ""})
    post_answers(applicant, solicitation=solicitation, organization=admin_org, data={"submit": ""})
    second_submit = post_answers(applicant, solicitation=solicitation, organization=admin_org, data={"submit": ""})

    application = SolicitationApplication.objects.get(solicitation=solicitation, organization=admin_org)
    assert second_submit.url == application.applicant_url
    assert submitted_email.delay_on_commit.call_count == 1


def test_new_user_creates_an_unverified_org_and_can_submit(client, user, solicitation):
    client.force_login(user)
    response = client.get(solicitation.apply_url())
    assert response.context["organization"] is None
    assert response.context["create_org_url"] in response.content.decode()

    created = client.post(response.context["create_org_url"], {"name": "Fresh Applicants"})
    organization = Organization.objects.get(name="Fresh Applicants")
    assert created.url == solicitation.apply_url()
    assert organization.verified is False

    application = post_application(client, solicitation=solicitation, organization=organization, data={"submit": ""})

    assert application.status == SolicitationApplication.Status.SUBMITTED


class TestSaveApplication:
    def answers(self, application, data):
        form = ApplicationAnswersForm(data, application=application, require_answers=False)
        assert form.is_valid(), form.errors
        return form

    def test_creates_the_application_with_its_answers(self, user, solicitation, admin_org, submitted_email):
        text = question(solicitation)
        unsaved = SolicitationApplication(solicitation=solicitation, organization=admin_org)

        application = save_application(
            solicitation=solicitation,
            organization=admin_org,
            answers=self.answers(unsaved, {answer_field_name(text): "Our plan"}),
            user=user,
            submit=True,
        )

        assert application.status == SolicitationApplication.Status.SUBMITTED
        assert application.submitted_by == user
        assert application.answers.get(question=text).answer == "Our plan"
        submitted_email.delay_on_commit.assert_called_once_with(application.pk)

    def test_sent_application_is_not_changed(self, user, solicitation, admin_org):
        sent = SolicitationApplicationFactory(
            solicitation=solicitation, organization=admin_org, status=SolicitationApplication.Status.SUBMITTED
        )
        text = question(solicitation)

        with pytest.raises(ApplicationNotEditable):
            save_application(
                solicitation=solicitation,
                organization=admin_org,
                answers=self.answers(sent, {answer_field_name(text): "Changed"}),
                user=user,
                submit=False,
            )

        assert not sent.answers.exists()


@pytest.mark.parametrize(
    "filename, expected_name",
    [
        ("plan.pdf", "plan.pdf"),
        ("2026.01.15 " + "x" * 200 + ".pdf", ("2026.01.15 " + "x" * 200)[:146] + ".pdf"),
    ],
)
def test_long_answer_file_names_are_shortened(filename, expected_name):
    path = answer_file_path(instance=None, filename=filename)

    assert path == f"solicitations/answers/{expected_name}"


def test_long_file_name_is_saved(applicant, solicitation, admin_org):
    upload = question(solicitation, QuestionType.FILE)
    name = "2026.01.15 Technical proposal for community health worker deployment in Kenya.pdf"

    application = post_application(
        applicant,
        solicitation=solicitation,
        organization=admin_org,
        data=file_answer(upload, name=name, action="submit"),
    )

    assert application.answers.get(question=upload).file_name.endswith(".pdf")


@pytest.mark.parametrize(
    "status, found",
    [(SolicitationApplication.Status.SUBMITTED, True), (SolicitationApplication.Status.DRAFT, False)],
)
def test_sent_application_stays_visible_after_the_solicitation_is_made_private(
    applicant, solicitation, admin_org, status, found
):
    SolicitationApplicationFactory(
        solicitation=solicitation, organization=admin_org, status=status, submitted_date=now()
    )
    solicitation.public = False
    solicitation.save()

    response = applicant.get(solicitation.apply_url())

    assert (response.status_code == 200) is found
    if found:
        assert response.context["organization"] == admin_org


def test_hidden_solicitation_is_logged_as_refused(applicant):
    solicitation = SolicitationFactory(status=Solicitation.Status.ACTIVE, public=False)

    with patch("commcare_connect.solicitation.views.apply.log_denied_as_not_found") as log:
        response = applicant.get(solicitation.apply_url())

    assert response.status_code == 404
    log.assert_called_once()


def test_unreadable_number_is_rejected_instead_of_clearing_the_saved_answer(applicant, solicitation, admin_org):
    number = question(solicitation, QuestionType.NUMBER, required=False)
    application = post_application(
        applicant,
        solicitation=solicitation,
        organization=admin_org,
        data={answer_field_name(number): "40", "save": ""},
    )

    response = post_answers(
        applicant,
        solicitation=solicitation,
        organization=admin_org,
        data={answer_field_name(number): "40 people", "save": ""},
    )

    assert response.status_code == 200
    assert response.context["form"].errors[answer_field_name(number)]
    assert application.answers.get(question=number).answer == "40"


def test_failing_to_delete_a_replaced_file_does_not_fail_the_submit(
    applicant, solicitation, admin_org, submitted_email, django_capture_on_commit_callbacks
):
    upload = question(solicitation, QuestionType.FILE, required=False)
    post_application(
        applicant,
        solicitation=solicitation,
        organization=admin_org,
        data=file_answer(upload, name="old.pdf"),
    )
    storage = SolicitationApplicationAnswer.file.field.storage

    with (
        patch.object(storage, "delete", side_effect=OSError("storage unavailable")),
        django_capture_on_commit_callbacks(execute=True),
    ):
        application = post_application(
            applicant,
            solicitation=solicitation,
            organization=admin_org,
            data=file_answer(upload, name="new.pdf", action="submit"),
        )

    assert application.status == SolicitationApplication.Status.SUBMITTED
    submitted_email.delay_on_commit.assert_called_once_with(application.pk)


def test_post_without_an_organization_is_refused(client, user, solicitation):
    client.force_login(user)

    response = client.post(solicitation.apply_url(), {"save": ""})

    assert response.status_code == 400
    assert not SolicitationApplication.objects.exists()


@pytest.mark.parametrize("status, links", [(Solicitation.Status.ACTIVE, True), (Solicitation.Status.CLOSED, False)])
def test_breadcrumb_links_to_the_marketplace_only_while_open(applicant, admin_org, status, links):
    solicitation = SolicitationFactory(public=True, status=status)

    content = applicant.get(solicitation.apply_url()).content.decode()

    detail_link = f'href="{reverse("marketplace:detail", args=[solicitation.solicitation_id])}"'
    assert (detail_link in content) is links
