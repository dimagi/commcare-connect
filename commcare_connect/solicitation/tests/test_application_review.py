from collections import namedtuple
from decimal import Decimal

import pytest
from django.http import Http404
from django.test import RequestFactory
from django.urls import reverse
from django.utils.timezone import now

from commcare_connect.solicitation.forms import ApplicationReviewForm
from commcare_connect.solicitation.models import Solicitation, SolicitationApplication, SolicitationReviewer
from commcare_connect.solicitation.services import (
    ApplicationNotReviewable,
    ReviewAlreadySubmitted,
    ReviewInput,
    pick_up_application,
    save_review,
)
from commcare_connect.solicitation.tests.factories import (
    SolicitationApplicationFactory,
    SolicitationApplicationReviewFactory,
    SolicitationEvaluationCriterionFactory,
    SolicitationFactory,
    SolicitationReviewerFactory,
)
from commcare_connect.solicitation.views import SolicitationReviewMixin
from commcare_connect.users.tests.factories import OrganizationFactory

pytestmark = pytest.mark.django_db

Status = SolicitationApplication.Status
Role = SolicitationReviewer.Role


@pytest.fixture
def solicitation(organization):
    return SolicitationFactory(organization=organization)


@pytest.fixture
def criteria(solicitation):
    return [
        SolicitationEvaluationCriterionFactory(solicitation=solicitation, weight=60),
        SolicitationEvaluationCriterionFactory(solicitation=solicitation, weight=40),
    ]


@pytest.fixture
def reviewer(solicitation, org_user_member):
    SolicitationReviewerFactory(solicitation=solicitation, user=org_user_member)
    return org_user_member


@pytest.fixture
def application(solicitation):
    return SolicitationApplicationFactory(solicitation=solicitation, status=Status.UNDER_REVIEW, submitted_date=now())


def _save(application, reviewer, scores, submit=False):
    return save_review(
        application, reviewer, ReviewInput(scores=scores, recommendation="", notes="", tags=[], submit=submit)
    )


def test_pick_up_moves_a_submitted_application_under_review_and_emails_once(
    application, reviewer, mock_send_mail, django_capture_on_commit_callbacks
):
    SolicitationApplication.objects.filter(pk=application.pk).update(status=Status.SUBMITTED)

    with django_capture_on_commit_callbacks(execute=True):
        pick_up_application(application, reviewer)
        pick_up_application(application, reviewer)

    application.refresh_from_db()
    assert application.status == Status.UNDER_REVIEW
    [email] = mock_send_mail.delay.call_args_list
    assert email.kwargs["recipient_list"] == [application.submitter_email]


@pytest.mark.parametrize("status", [Status.DRAFT, Status.AWARDED, Status.REJECTED, Status.WITHDRAWN])
def test_pick_up_refuses_applications_that_are_not_submitted(application, reviewer, mock_send_mail, status):
    SolicitationApplication.objects.filter(pk=application.pk).update(status=status)

    with pytest.raises(ApplicationNotReviewable):
        pick_up_application(application, reviewer)

    application.refresh_from_db()
    assert application.status == status
    assert not mock_send_mail.delay.called


def test_save_review_keeps_one_review_with_its_scores(application, reviewer, criteria):
    first, second = criteria

    draft = _save(application, reviewer, {first: (8, "Strong"), second: (None, "")})
    assert draft.submitted_date is None
    assert draft.overall_score == Decimal("48.00")

    submitted = _save(application, reviewer, {first: (8, "Strong"), second: (5, "")}, submit=True)

    assert submitted.pk == draft.pk
    assert submitted.submitted_date is not None
    assert submitted.overall_score == Decimal("68.00")
    assert {(s.criterion, s.score, s.comment) for s in submitted.criterion_scores.all()} == {
        (first, 8, "Strong"),
        (second, 5, ""),
    }


def test_save_review_removes_a_score_that_was_cleared(application, reviewer, criteria):
    first, second = criteria
    _save(application, reviewer, {first: (8, ""), second: (5, "")})

    review = _save(application, reviewer, {first: (8, ""), second: (None, "")})

    assert [s.criterion for s in review.criterion_scores.all()] == [first]
    assert review.overall_score == Decimal("48.00")


def test_a_submitted_review_is_locked(application, reviewer, criteria):
    scores = {criterion: (7, "") for criterion in criteria}
    _save(application, reviewer, scores, submit=True)

    with pytest.raises(ReviewAlreadySubmitted):
        _save(application, reviewer, scores)


@pytest.mark.parametrize("status", [Status.SUBMITTED, Status.AWARDED, Status.REJECTED, Status.WITHDRAWN])
def test_reviews_only_change_while_the_application_is_under_review(application, reviewer, criteria, status):
    SolicitationApplication.objects.filter(pk=application.pk).update(status=status)

    with pytest.raises(ApplicationNotReviewable):
        _save(application, reviewer, {criterion: (7, "") for criterion in criteria})

    assert not application.reviews.exists()


ReviewFormCase = namedtuple("ReviewFormCase", "first_score first_comment submit error")


@pytest.mark.parametrize(
    "case",
    [
        ReviewFormCase("8", "", False, None),
        ReviewFormCase("", "", False, None),
        ReviewFormCase("", "", True, "Score every criterion before submitting."),
        ReviewFormCase("", "Too vague", False, "Score this criterion to keep its comment."),
        ReviewFormCase("11", "", False, "Select a valid choice. 11 is not one of the available choices."),
        ReviewFormCase("0", "", False, "Select a valid choice. 0 is not one of the available choices."),
    ],
)
def test_review_form(criteria, case):
    first, second = criteria
    data = {
        f"score_{first.pk}": case.first_score,
        f"comment_{first.pk}": case.first_comment,
        f"score_{second.pk}": "5",
        "tags": "budget\n\nfield team\n",
    }

    form = ApplicationReviewForm(data, criteria=criteria, submit=case.submit)

    assert form.is_valid() is (case.error is None)
    if case.error:
        assert form.errors[f"score_{first.pk}"] == [case.error]
    else:
        assert form.cleaned_data["tags"] == ["budget", "field team"]


def _review_gate(user, organization, solicitation):
    view = SolicitationReviewMixin()
    view.request = RequestFactory().get("/")
    view.request.user = user
    view.request.org = organization
    view.kwargs = {"solicitation_id": solicitation.solicitation_id}
    return view


@pytest.mark.parametrize("role", [Role.REVIEWER, Role.OBSERVER])
def test_review_gate_lets_the_review_team_in(organization, solicitation, org_user_member, role):
    SolicitationReviewerFactory(solicitation=solicitation, user=org_user_member, role=role)

    gate = _review_gate(org_user_member, organization, solicitation)

    assert gate.solicitation == solicitation
    assert gate.can_score is (role == Role.REVIEWER)


GateCase = namedtuple("GateCase", "posted_here on_team status")


@pytest.mark.parametrize(
    "case",
    [
        GateCase(True, False, Solicitation.Status.ACTIVE),
        GateCase(False, True, Solicitation.Status.ACTIVE),
        GateCase(True, True, Solicitation.Status.CANCELLED),
    ],
    ids=["off the review team", "another organization's", "cancelled"],
)
def test_review_gate_turns_away(organization, org_user_member, case):
    posted_by = organization if case.posted_here else OrganizationFactory()
    solicitation = SolicitationFactory(organization=posted_by, status=case.status)
    if case.on_team:
        SolicitationReviewerFactory(solicitation=solicitation, user=org_user_member)

    with pytest.raises(Http404):
        _review_gate(org_user_member, organization, solicitation).solicitation


def _review_url(application, url_name="application"):
    solicitation = application.solicitation
    return reverse(
        f"solicitation_reviews:{url_name}",
        args=[solicitation.organization.slug, solicitation.solicitation_id, application.application_id],
    )


TeamReviewsCase = namedtuple("TeamReviewsCase", "hide_scores role own_review_submitted shown")


@pytest.mark.usefixtures("solicitations_on")
@pytest.mark.parametrize(
    "case",
    [
        TeamReviewsCase(True, Role.REVIEWER, False, False),
        TeamReviewsCase(True, Role.REVIEWER, True, True),
        TeamReviewsCase(False, Role.REVIEWER, False, True),
        TeamReviewsCase(True, Role.OBSERVER, False, True),
    ],
)
def test_team_reviews_are_hidden_until_the_reviewer_submits(client, application, org_user_member, case):
    solicitation = application.solicitation
    Solicitation.objects.filter(pk=solicitation.pk).update(hide_scores_until_submit=case.hide_scores)
    SolicitationReviewerFactory(solicitation=solicitation, user=org_user_member, role=case.role)
    teammate_review = SolicitationApplicationReviewFactory(application=application, submitted=True)
    SolicitationApplicationReviewFactory(application=application, submitted=False)
    if case.own_review_submitted:
        SolicitationApplicationReviewFactory(application=application, reviewer=org_user_member, submitted=True)
    client.force_login(org_user_member)

    response = client.get(_review_url(application))

    team_reviews = response.context["team_reviews"]
    assert (list(team_reviews) if case.shown else team_reviews) == ([teammate_review] if case.shown else None)


@pytest.mark.usefixtures("solicitations_on")
def test_reviewer_submits_from_the_review_page(client, application, reviewer, criteria):
    first, second = criteria
    client.force_login(reviewer)

    client.post(
        _review_url(application),
        {f"score_{first.pk}": "9", f"score_{second.pk}": "6", "recommendation": "approve", "submit": ""},
    )

    review = application.reviews.get(reviewer=reviewer)
    assert review.submitted_date is not None
    assert review.recommendation == "approve"
    assert review.overall_score == Decimal("78.00")


@pytest.mark.usefixtures("solicitations_on")
def test_reviewer_sees_applications_under_review_first(client, application, reviewer):
    solicitation = application.solicitation
    newer = SolicitationApplicationFactory(solicitation=solicitation, status=Status.SUBMITTED, submitted_date=now())
    client.force_login(reviewer)

    response = client.get(
        reverse(
            "solicitation_reviews:applications", args=[solicitation.organization.slug, solicitation.solicitation_id]
        )
    )

    assert [row.record for row in response.context["table"].rows] == [application, newer]


@pytest.mark.usefixtures("solicitations_on", "criteria")
@pytest.mark.parametrize("url_name", ["application", "pick_up"])
def test_observers_cannot_score_or_pick_up(client, application, org_user_member, url_name):
    solicitation = application.solicitation
    SolicitationReviewerFactory(solicitation=solicitation, user=org_user_member, role=Role.OBSERVER)
    client.force_login(org_user_member)
    scores = {f"score_{criterion.pk}": "7" for criterion in solicitation.criteria.all()}

    response = client.post(_review_url(application, url_name), scores | {"submit": ""})

    assert response.status_code == 403
    assert not application.reviews.exists()
