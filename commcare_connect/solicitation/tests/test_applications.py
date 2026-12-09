from datetime import UTC, datetime
from decimal import Decimal
from http import HTTPStatus

import pytest
from django.urls import reverse
from waffle.testutils import override_switch

from commcare_connect.flags.switch_names import SOLICITATIONS
from commcare_connect.solicitation.models import SolicitationApplication, SolicitationApplicationReview
from commcare_connect.solicitation.tables import SolicitationApplicationTable
from commcare_connect.solicitation.tests.factories import (
    SolicitationApplicationFactory,
    SolicitationApplicationReviewFactory,
    SolicitationFactory,
    SolicitationReviewerFactory,
)

Status = SolicitationApplication.Status
Recommendation = SolicitationApplicationReview.Recommendation


@pytest.fixture
def solicitation(program_manager_org):
    return SolicitationFactory(organization=program_manager_org)


@pytest.fixture(params=["program_manager_org_user_member", "org_user_admin"])
def non_pm_admin_organization(request, client):
    user = request.getfixturevalue(request.param)
    client.force_login(user)
    return user.memberships.get().organization


@pytest.mark.django_db
class TestApplicationQuerySet:
    def test_with_review_summary(self, solicitation):
        application = SolicitationApplicationFactory(solicitation=solicitation, status=Status.UNDER_REVIEW)
        reviewer = SolicitationReviewerFactory(solicitation=solicitation).user
        SolicitationApplicationReviewFactory(
            application=application,
            reviewer=reviewer,
            overall_score=80,
            recommendation=Recommendation.APPROVE,
            submitted=True,
        )
        # By someone no longer assigned: still in the score and recommendations, not in progress.
        SolicitationApplicationReviewFactory(
            application=application,
            overall_score=60,
            recommendation=Recommendation.REJECT,
            submitted=True,
        )
        # A draft review counts nowhere.
        SolicitationApplicationReviewFactory(
            application=application, overall_score=10, recommendation=Recommendation.REJECT
        )

        # Observers don't count towards progress.
        SolicitationReviewerFactory(solicitation=solicitation, role="observer")

        [row] = solicitation.applications.with_review_summary()

        assert (row.average_score, row.reviewed_count, row.reviewer_count) == (70, 1, 1)
        assert (row.approve_count, row.reject_count, row.needs_revision_count) == (1, 1, 0)

    def test_responses_exclude_drafts_and_withdrawn(self, solicitation):
        applications = {
            status: SolicitationApplicationFactory(solicitation=solicitation, status=status) for status in Status
        }

        expected = {app for status, app in applications.items() if status not in (Status.DRAFT, Status.WITHDRAWN)}
        assert set(solicitation.applications.responses()) == expected

    def test_review_progress_uses_each_applications_own_solicitation(self, solicitation):
        reviewed = SolicitationApplicationFactory(solicitation=solicitation)
        reviewer = SolicitationReviewerFactory(solicitation=solicitation).user
        SolicitationApplicationReviewFactory(application=reviewed, reviewer=reviewer, submitted=True)
        other = SolicitationApplicationFactory(
            solicitation=SolicitationFactory(organization=solicitation.organization)
        )
        SolicitationReviewerFactory.create_batch(2, solicitation=other.solicitation)
        # Reviews other.solicitation's application, but isn't one of its reviewers.
        SolicitationApplicationReviewFactory(application=other, reviewer=reviewer, submitted=True)

        rows = SolicitationApplication.objects.filter(pk__in=[reviewed.pk, other.pk]).with_review_summary()

        progress = {row.pk: (row.reviewed_count, row.reviewer_count) for row in rows}
        assert progress == {reviewed.pk: (1, 1), other.pk: (0, 2)}


def received_url(organization):
    return reverse("received_applications:list", args=(organization.slug,))


@pytest.mark.django_db
class TestReceivedApplicationsView:
    def test_lists_responses_to_the_organizations_solicitations(self, pm_client, program_manager_org, solicitation):
        submitted = SolicitationApplicationFactory(solicitation=solicitation, status=Status.SUBMITTED)
        other_solicitation = SolicitationFactory(organization=program_manager_org)
        under_review = SolicitationApplicationFactory(solicitation=other_solicitation, status=Status.UNDER_REVIEW)
        SolicitationApplicationFactory(solicitation=solicitation, status=Status.DRAFT)
        SolicitationApplicationFactory(status=Status.SUBMITTED)

        response = pm_client.get(received_url(program_manager_org))

        assert {row.record for row in response.context["table"].rows} == {submitted, under_review}

    def test_lists_applications_under_review_first_then_newest(self, pm_client, program_manager_org, solicitation):
        expected = [
            SolicitationApplicationFactory(solicitation=solicitation, status=status, submitted_date=submitted_date)
            for status, submitted_date in [
                (Status.UNDER_REVIEW, datetime(2026, 3, 2, tzinfo=UTC)),
                (Status.UNDER_REVIEW, datetime(2026, 3, 1, tzinfo=UTC)),
                (Status.REJECTED, datetime(2026, 3, 4, tzinfo=UTC)),
                (Status.AWARDED, datetime(2026, 3, 3, tzinfo=UTC)),
            ]
        ]

        response = pm_client.get(received_url(program_manager_org))

        assert [row.record for row in response.context["table"].rows] == expected

    def test_solicitation_filter_offers_only_the_organizations_solicitations(
        self, pm_client, program_manager_org, solicitation
    ):
        SolicitationApplicationFactory(solicitation=solicitation, status=Status.SUBMITTED)
        other_solicitation = SolicitationFactory(organization=program_manager_org)
        SolicitationApplicationFactory(solicitation=other_solicitation, status=Status.SUBMITTED)
        SolicitationFactory()

        response = pm_client.get(f"{received_url(program_manager_org)}?solicitation={solicitation.solicitation_id}")

        assert [row.record.solicitation for row in response.context["table"].rows] == [solicitation]
        choices = response.context["filter"].form.fields["solicitation"].queryset
        assert set(choices) == {solicitation, other_solicitation}

    def test_solicitation_filter_refuses_another_organizations_solicitation(self, pm_client, program_manager_org):
        other = SolicitationApplicationFactory(status=Status.SUBMITTED).solicitation

        response = pm_client.get(f"{received_url(program_manager_org)}?solicitation={other.solicitation_id}")

        assert list(response.context["table"].rows) == []

    def test_responses_link_preselects_the_solicitation(self, pm_client, solicitation):
        response = pm_client.get(reverse("solicitation:list", args=(solicitation.organization.slug,)))

        expected = f'href="{received_url(solicitation.organization)}?solicitation={solicitation.solicitation_id}"'
        assert expected in response.content.decode()

    def test_not_found_for_non_pm_admins(self, client, non_pm_admin_organization):
        with override_switch(SOLICITATIONS, active=True):
            assert client.get(received_url(non_pm_admin_organization)).status_code == HTTPStatus.NOT_FOUND

    @pytest.mark.parametrize(
        "query, expected_shortlisted",
        [("", [True, False]), ("?shortlisted=on", [True])],
    )
    def test_shortlisted_toggle_shows_only_shortlisted(self, pm_client, solicitation, query, expected_shortlisted):
        for shortlisted in (True, False):
            SolicitationApplicationFactory(
                solicitation=solicitation, status=Status.UNDER_REVIEW, shortlisted=shortlisted
            )

        response = pm_client.get(received_url(solicitation.organization) + query)

        rows = response.context["table"].rows
        assert sorted(row.record.shortlisted for row in rows) == sorted(expected_shortlisted)

    @pytest.mark.parametrize(
        "query, expected_statuses",
        [("", {Status.SUBMITTED, Status.UNDER_REVIEW}), ("?status=under_review", {Status.UNDER_REVIEW})],
    )
    def test_status_filter(self, pm_client, solicitation, query, expected_statuses):
        for status in (Status.SUBMITTED, Status.UNDER_REVIEW):
            SolicitationApplicationFactory(solicitation=solicitation, status=status)

        response = pm_client.get(received_url(solicitation.organization) + query)

        assert {row.record.status for row in response.context["table"].rows} == expected_statuses

    def test_status_filter_offers_only_response_statuses(self, pm_client, solicitation):
        response = pm_client.get(received_url(solicitation.organization))

        choices = {value for value, _ in response.context["filter"].form.fields["status"].choices if value}
        assert choices == {Status.SUBMITTED, Status.UNDER_REVIEW, Status.AWARDED, Status.REJECTED}

    @pytest.mark.parametrize(
        "query, applied_count",
        [("", 0), ("?shortlisted=on", 1), ("?status=awarded", 1), ("?status=awarded&shortlisted=on", 2)],
    )
    def test_clear_filters_shows_only_when_filters_apply(self, pm_client, solicitation, query, applied_count):
        response = pm_client.get(received_url(solicitation.organization) + query)

        assert response.context["filters_applied_count"] == applied_count
        assert ("Clear filters" in response.content.decode()) is bool(applied_count)


@pytest.mark.django_db
class TestSolicitationApplicationTable:
    def cell(self, application, column):
        rows = SolicitationApplication.objects.filter(pk=application.pk).with_review_summary()
        return SolicitationApplicationTable(rows).rows[0].get_cell(column)

    def test_recommendations(self):
        application = SolicitationApplicationFactory(status=Status.UNDER_REVIEW)
        for recommendation in (Recommendation.APPROVE, Recommendation.APPROVE, Recommendation.NEEDS_REVISION):
            SolicitationApplicationReviewFactory(
                application=application, recommendation=recommendation, submitted=True
            )

        cell = self.cell(application=application, column="recommendations")

        assert "Approve: 2" in cell
        assert "Needs Revision: 1" in cell
        assert "Reject" not in cell

    def test_average_score_rounds_half_up(self):
        application = SolicitationApplicationFactory(status=Status.UNDER_REVIEW)
        for score in (70, 75):
            SolicitationApplicationReviewFactory(application=application, overall_score=score, submitted=True)

        assert self.cell(application=application, column="average_score") == Decimal(73)

    @pytest.mark.parametrize("is_descending, expected", [(False, [60, 80, None]), (True, [80, 60, None])])
    def test_average_score_sorts_unscored_last(self, is_descending, expected):
        for score in (80, None, 60):
            application = SolicitationApplicationFactory(status=Status.UNDER_REVIEW)
            if score is not None:
                SolicitationApplicationReviewFactory(application=application, overall_score=score, submitted=True)
        table = SolicitationApplicationTable(
            SolicitationApplication.objects.with_review_summary(),
            order_by="-average_score" if is_descending else "average_score",
        )

        assert [row.record.average_score for row in table.rows] == expected

    @pytest.mark.parametrize("column", ["solicitation", "organization", "submitted_date", "status", "shortlisted"])
    @pytest.mark.parametrize("prefix", ["", "-"])
    def test_sorting_keeps_ties_in_primary_key_order(self, column, prefix):
        table = SolicitationApplicationTable(
            SolicitationApplication.objects.with_review_summary(), order_by=f"{prefix}{column}"
        )

        assert table.data.data.query.order_by[-1] == f"{prefix}pk"

    @pytest.mark.parametrize("shortlisted, expected", [(True, "Shortlisted"), (False, "Not shortlisted")])
    def test_shortlisted_shows_a_star(self, shortlisted, expected):
        SolicitationApplicationFactory(shortlisted=shortlisted)
        table = SolicitationApplicationTable(SolicitationApplication.objects.with_review_summary())

        assert f">{expected}<" in table.rows[0].get_cell("shortlisted")

    def test_only_applications_under_review_can_be_selected(self):
        under_review = SolicitationApplicationFactory(status=Status.UNDER_REVIEW)
        submitted = SolicitationApplicationFactory(status=Status.SUBMITTED)
        table = SolicitationApplicationTable(SolicitationApplication.objects.with_review_summary().order_by("pk"))

        checkboxes = {row.record: row.get_cell("select") for row in table.rows}

        assert "disabled" not in checkboxes[under_review]
        assert "disabled" in checkboxes[submitted]


SHORTLISTED = "Your application to Malaria outreach has been shortlisted"
UPDATE = "Update on your application to Malaria outreach"


def bulk_action(client, organization, action, applications, current_url=None):
    headers = {"HX-Request": "true", "HX-Current-URL": f"http://testserver{current_url}"} if current_url else {}
    return client.post(
        reverse(f"received_applications:{action}", args=(organization.slug,)),
        {"ids": [application.pk for application in applications]},
        headers=headers,
    )


@pytest.mark.django_db
class TestApplicationBulkActions:
    @pytest.mark.parametrize(
        "action, shortlisted, expected_shortlisted, expected_status, subject",
        [
            ("shortlist", False, True, Status.UNDER_REVIEW, SHORTLISTED),
            ("shortlist", True, True, Status.UNDER_REVIEW, None),
            ("unshortlist", True, False, Status.UNDER_REVIEW, UPDATE),
            ("unshortlist", False, False, Status.UNDER_REVIEW, None),
            ("reject", False, False, Status.REJECTED, UPDATE),
        ],
    )
    def test_action_changes_and_emails_only_applications_it_changes(
        self,
        pm_client,
        solicitation,
        mock_send_mail,
        django_capture_on_commit_callbacks,
        action,
        shortlisted,
        expected_shortlisted,
        expected_status,
        subject,
    ):
        solicitation.title = "Malaria outreach"
        solicitation.save()
        application = SolicitationApplicationFactory(
            solicitation=solicitation, status=Status.UNDER_REVIEW, shortlisted=shortlisted
        )

        with django_capture_on_commit_callbacks(execute=True):
            bulk_action(pm_client, solicitation.organization, action, [application])

        application.refresh_from_db()
        assert (application.shortlisted, application.status) == (expected_shortlisted, expected_status)
        sent = [
            (call.kwargs["subject"], call.kwargs["recipient_list"]) for call in mock_send_mail.delay.call_args_list
        ]
        assert sent == ([(subject, [application.submitter_email])] if subject else [])

    @pytest.mark.parametrize("action", ["shortlist", "unshortlist", "reject"])
    def test_refuses_applications_not_under_review_or_from_another_organization(
        self, pm_client, solicitation, mock_send_mail, action
    ):
        under_review = SolicitationApplicationFactory(solicitation=solicitation, status=Status.UNDER_REVIEW)
        for refused in (
            SolicitationApplicationFactory(solicitation=solicitation, status=Status.SUBMITTED),
            SolicitationApplicationFactory(status=Status.UNDER_REVIEW),
        ):
            response = bulk_action(pm_client, solicitation.organization, action, [under_review, refused])

            assert response.status_code == HTTPStatus.BAD_REQUEST
        under_review.refresh_from_db()
        assert (under_review.shortlisted, under_review.status) == (False, Status.UNDER_REVIEW)
        mock_send_mail.delay.assert_not_called()

    @pytest.mark.parametrize("query", ["?status=under_review&page=2", None])
    def test_returns_to_the_page_as_the_pm_left_it(self, pm_client, solicitation, query):
        application = SolicitationApplicationFactory(solicitation=solicitation, status=Status.UNDER_REVIEW)
        list_url = received_url(solicitation.organization)

        response = bulk_action(
            pm_client, solicitation.organization, "shortlist", [application], query and list_url + query
        )

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == list_url + (query or "")

    def test_not_found_for_non_pm_admins(self, client, non_pm_admin_organization):
        application = SolicitationApplicationFactory(
            solicitation=SolicitationFactory(organization=non_pm_admin_organization), status=Status.UNDER_REVIEW
        )

        with override_switch(SOLICITATIONS, active=True):
            response = bulk_action(client, non_pm_admin_organization, "shortlist", [application])

        assert response.status_code == HTTPStatus.NOT_FOUND
        application.refresh_from_db()
        assert application.shortlisted is False
