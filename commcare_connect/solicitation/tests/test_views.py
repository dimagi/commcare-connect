import re
from datetime import timedelta
from http import HTTPStatus
from urllib.parse import urlencode

import pytest
from allauth.utils import build_absolute_uri
from django.urls import reverse
from django.utils.timezone import now
from waffle.testutils import override_switch

from commcare_connect.flags.switch_names import SOLICITATIONS
from commcare_connect.program.tests.factories import _get_default_country
from commcare_connect.solicitation.models import (
    Solicitation,
    SolicitationApplication,
    SolicitationInvitation,
    SolicitationReviewer,
)
from commcare_connect.solicitation.tables import SolicitationTable
from commcare_connect.solicitation.tasks import send_reviewer_assignment_emails, send_solicitation_invite_emails
from commcare_connect.solicitation.tests.conftest import deadline
from commcare_connect.solicitation.tests.factories import (
    SolicitationApplicationFactory,
    SolicitationEvaluationCriterionFactory,
    SolicitationFactory,
    SolicitationInvitationFactory,
    SolicitationQuestionFactory,
    SolicitationReviewerFactory,
)
from commcare_connect.solicitation.views import SolicitationListView
from commcare_connect.users.tests.factories import MembershipFactory, OrganizationFactory, UserFactory
from commcare_connect.utils.test_utils import grant_all_org_access

Status = SolicitationApplication.Status


@pytest.mark.django_db
def test_queryset_counts(rf, program_manager_org):
    solicitation = SolicitationFactory(organization=program_manager_org)
    for status in Status:
        SolicitationApplicationFactory(solicitation=solicitation, status=status)
    SolicitationInvitationFactory.create_batch(3, solicitation=solicitation)
    SolicitationReviewerFactory.create_batch(2, solicitation=solicitation)
    empty = SolicitationFactory(organization=program_manager_org)
    SolicitationApplicationFactory(status=Status.SUBMITTED)  # another org's solicitation

    request = rf.get("/")
    request.org = program_manager_org
    view = SolicitationListView()
    view.setup(request)

    counts = {s.pk: (s.response_count, s.invited_count, s.reviewer_count) for s in view.get_queryset()}

    # Every status except draft and withdrawn counts as a response; the counts don't inflate each other.
    assert counts == {solicitation.pk: (len(Status) - 2, 3, 2), empty.pk: (0, 0, 0)}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "status, items, page_steps",
    [
        (Solicitation.Status.DRAFT, ["Manage Review Team", "Cancel"], ["reviewers"]),
        (Solicitation.Status.SCHEDULED, ["Invite Organizations", "Manage Review Team"], ["invitations", "reviewers"]),
        (
            Solicitation.Status.ACTIVE,
            ["Invite Organizations", "Manage Review Team", "Close", "Cancel"],
            ["invitations", "reviewers"],
        ),
        (Solicitation.Status.CLOSED, ["Manage Review Team"], ["reviewers"]),
        (Solicitation.Status.CANCELLED, [], []),
    ],
)
def test_row_menu(rf, program_manager_org, status, items, page_steps):
    request = rf.get("/")
    request.org = program_manager_org
    solicitation = SolicitationFactory(
        organization=program_manager_org, status=status, scheduled=status == Solicitation.Status.SCHEDULED
    )
    table = SolicitationTable([solicitation])
    table.request = request

    links = re.findall(
        r'<a href="([^"]+)"\s*(hx-boost="false")?[^>]*>\s*(.+?)\s*</a>', table.render_actions(solicitation)
    )

    assert [title for _url, _boost, title in links] == items
    # Invitations and reviewers are pages that navigate; close and cancel load their form into the list page's modal.
    assert [url for url, boost, _title in links if boost] == [step_url(step, solicitation) for step in page_steps]


@pytest.mark.django_db
class TestSolicitationListAccess:
    @pytest.mark.parametrize(
        "switch_active, org_kwargs, role, expected",
        [
            (True, {"program_manager": True}, "admin", HTTPStatus.OK),
            (False, {"program_manager": True}, "admin", HTTPStatus.NOT_FOUND),
            (True, {"program_manager": True}, "member", HTTPStatus.NOT_FOUND),
            (True, {"funder": True}, "admin", HTTPStatus.NOT_FOUND),
            (True, {}, "admin", HTTPStatus.NOT_FOUND),
        ],
    )
    def test_access(self, client, switch_active, org_kwargs, role, expected):
        membership = MembershipFactory(organization=OrganizationFactory(**org_kwargs), role=role)
        client.force_login(membership.user)

        with override_switch(SOLICITATIONS, active=switch_active):
            response = client.get(reverse("solicitation:list", args=(membership.organization.slug,)))

        assert response.status_code == expected


@pytest.mark.django_db
@pytest.mark.parametrize(
    "url_name, per_solicitation",
    [
        ("solicitation:list", False),
        ("solicitation:create", False),
        ("solicitation:details", True),
        ("solicitation:criteria", True),
        ("solicitation:questions", True),
        ("solicitation:publish", True),
        ("solicitation:invitations", True),
        ("solicitation:reviewers", True),
        ("received_applications:list", False),
    ],
)
@pytest.mark.parametrize("program_manager, expected", [(True, HTTPStatus.OK), (False, HTTPStatus.NOT_FOUND)])
def test_llo_directory_staff_manage_program_manager_orgs_solicitations(
    client, user_with_directory_access, url_name, per_solicitation, program_manager, expected
):
    solicitation = SolicitationFactory(
        organization__program_manager=program_manager, status=Solicitation.Status.ACTIVE
    )
    args = [solicitation.organization.slug]
    if per_solicitation:
        args.append(solicitation.solicitation_id)
    client.force_login(user_with_directory_access)

    with override_switch(SOLICITATIONS, active=True):
        response = client.get(reverse(url_name, args=args))

    assert response.status_code == expected


@pytest.mark.django_db
@pytest.mark.parametrize("program_manager", [True, False])
def test_llo_directory_staff_shortlist_program_manager_orgs_applications(
    client, user_with_directory_access, program_manager
):
    application = SolicitationApplicationFactory(
        solicitation__organization__program_manager=program_manager,
        status=SolicitationApplication.Status.UNDER_REVIEW,
    )
    client.force_login(user_with_directory_access)
    url = reverse("received_applications:shortlist", args=[application.solicitation.organization.slug])

    with override_switch(SOLICITATIONS, active=True):
        response = client.post(url, {"ids": [application.pk]})

    application.refresh_from_db()
    assert application.shortlisted == program_manager
    assert response.status_code == (HTTPStatus.FOUND if program_manager else HTTPStatus.NOT_FOUND)


@pytest.mark.django_db
class TestSolicitationNavItem:
    @pytest.mark.parametrize(
        "switch_active, program_manager, role, shown",
        [
            (True, True, "admin", True),
            (False, True, "admin", False),
            (True, True, "member", False),
            (True, False, "admin", False),
        ],
    )
    def test_nav_item(self, client, switch_active, program_manager, role, shown):
        membership = MembershipFactory(organization__program_manager=program_manager, role=role)
        org = membership.organization
        client.force_login(membership.user)

        with override_switch(SOLICITATIONS, active=switch_active):
            response = client.get(reverse("opportunity:list", args=(org.slug,)))

        assert (reverse("solicitation:list", args=(org.slug,)) in response.content.decode()) is shown

    @pytest.mark.parametrize("program_manager", [True, False])
    def test_staff_see_it_only_in_program_manager_orgs(self, client, program_manager):
        # Only program manager orgs post solicitations, so staff who can open any org don't get it in the others.
        org = OrganizationFactory(program_manager=program_manager)
        client.force_login(grant_all_org_access(UserFactory()))

        with override_switch(SOLICITATIONS, active=True):
            content = client.get(reverse("opportunity:list", args=(org.slug,))).content.decode()

        assert (reverse("solicitation:list", args=(org.slug,)) in content) is program_manager
        assert (reverse("received_applications:list", args=(org.slug,)) in content) is program_manager


@pytest.mark.django_db
@pytest.mark.parametrize("url_name", ["solicitation:list", "solicitation:create", "received_applications:list"])
@pytest.mark.parametrize("program_manager, status", [(True, HTTPStatus.OK), (False, HTTPStatus.NOT_FOUND)])
def test_staff_manage_solicitations_only_in_program_manager_orgs(client, url_name, program_manager, status):
    org = OrganizationFactory(program_manager=program_manager)
    client.force_login(grant_all_org_access(UserFactory()))

    with override_switch(SOLICITATIONS, active=True):
        response = client.get(reverse(url_name, args=(org.slug,)))

    assert response.status_code == status


STEPS = ("details", "criteria", "questions", "publish")


def step_url(step, solicitation):
    return reverse(f"solicitation:{step}", args=(solicitation.organization.slug, solicitation.solicitation_id))


@pytest.mark.django_db
class TestSolicitationSteps:
    @pytest.fixture
    def draft(self, program_manager_org):
        return SolicitationFactory(organization=program_manager_org, country=_get_default_country())

    def test_create_saves_draft_then_goes_to_criteria(self, pm_client, program_manager_org, draft_data):
        response = pm_client.post(reverse("solicitation:create", args=(program_manager_org.slug,)), draft_data)

        solicitation = Solicitation.objects.get(organization=program_manager_org)
        assert solicitation.status == Solicitation.Status.DRAFT
        assert response.url == step_url("criteria", solicitation)

    def test_criteria_step_saves_rows(self, pm_client, draft, program_manager_org_user_admin):
        data = {
            "criteria-TOTAL_FORMS": 1,
            "criteria-INITIAL_FORMS": 0,
            "criteria-0-label": "Technical expertise",
            "criteria-0-weight": 100,
        }

        response = pm_client.post(step_url("criteria", draft), data)

        assert response.url == step_url("questions", draft)
        criterion = draft.criteria.get()
        assert (criterion.label, criterion.weight, criterion.created_by) == (
            "Technical expertise",
            100,
            program_manager_org_user_admin.email,
        )

    def test_questions_step_links_saved_criterion(self, pm_client, draft):
        criterion = SolicitationEvaluationCriterionFactory(solicitation=draft)
        data = {
            "questions-TOTAL_FORMS": 1,
            "questions-INITIAL_FORMS": 0,
            "questions-0-text": "Describe your team",
            "questions-0-question_type": "text",
            "questions-0-criterion": criterion.pk,
        }

        response = pm_client.post(step_url("questions", draft), data)

        assert response.url == step_url("publish", draft)
        assert draft.questions.get().criterion == criterion

    @pytest.mark.parametrize("public", [True, False])
    def test_publish_redirects_private_solicitations_to_invitations(self, pm_client, draft, public):
        draft.public = public
        draft.save()
        SolicitationEvaluationCriterionFactory(solicitation=draft, weight=100)

        response = pm_client.post(step_url("publish", draft))

        expected = (
            reverse("solicitation:list", args=(draft.organization.slug,)) if public else step_url("invitations", draft)
        )
        assert response.url == expected

    @pytest.mark.parametrize("weight, published", [(100, True), (90, False)])
    def test_publish(self, pm_client, draft, weight, published):
        SolicitationEvaluationCriterionFactory(solicitation=draft, weight=weight)

        response = pm_client.post(step_url("publish", draft))

        draft.refresh_from_db()
        assert (draft.status == Solicitation.Status.ACTIVE) is published
        assert response.status_code == (HTTPStatus.FOUND if published else HTTPStatus.OK)

    @pytest.mark.parametrize("scheduled", [False, True])
    @pytest.mark.parametrize(
        "go_live_days, expected_status", [(None, Solicitation.Status.ACTIVE), (2, Solicitation.Status.SCHEDULED)]
    )
    def test_publish_now_or_reschedule(
        self,
        pm_client,
        program_manager_org,
        mock_send_mail,
        django_capture_on_commit_callbacks,
        scheduled,
        go_live_days,
        expected_status,
    ):
        """Until it goes live, a draft or scheduled solicitation can be published now or (re)scheduled.

        Organizations invited while it was scheduled are emailed once it's published.
        """
        solicitation = SolicitationFactory(
            organization=program_manager_org, country=_get_default_country(), scheduled=scheduled
        )
        SolicitationEvaluationCriterionFactory(solicitation=solicitation, weight=100)
        invited_org = MembershipFactory().organization
        SolicitationInvitationFactory(solicitation=solicitation, organization=invited_org)
        data = {} if go_live_days is None else {"schedule": "on", "go_live_date": deadline(go_live_days)}

        with django_capture_on_commit_callbacks(execute=True):
            response = pm_client.post(step_url("publish", solicitation), data)

        assert response.status_code == HTTPStatus.FOUND
        solicitation.refresh_from_db()
        saved_go_live = solicitation.go_live_date and solicitation.go_live_date.strftime("%Y-%m-%dT%H:%M")
        assert (solicitation.status, saved_go_live) == (expected_status, data.get("go_live_date"))
        assert sent_to(mock_send_mail) == (
            [invited_org.get_member_emails()] if expected_status == Solicitation.Status.ACTIVE else []
        )

    @pytest.mark.parametrize("step", STEPS)
    def test_scheduled_solicitation_opens_only_its_review_page(self, pm_client, program_manager_org, step):
        solicitation = SolicitationFactory(organization=program_manager_org, scheduled=True)

        response = pm_client.get(step_url(step, solicitation))

        if step == "publish":
            assert response.status_code == HTTPStatus.OK
            assert step_url("unschedule", solicitation) in response.content.decode()
        else:
            assert response.status_code == HTTPStatus.NOT_FOUND

    @pytest.mark.parametrize("step", ["criteria", "questions"])
    def test_active_solicitation_locks_criteria_and_questions(self, pm_client, program_manager_org, step):
        solicitation = SolicitationFactory(organization=program_manager_org, status=Solicitation.Status.ACTIVE)
        criterion = SolicitationEvaluationCriterionFactory(solicitation=solicitation, weight=100)
        question = SolicitationQuestionFactory(solicitation=solicitation, text="Original")
        data = {
            f"{step}-TOTAL_FORMS": 1,
            f"{step}-INITIAL_FORMS": 1,
            f"{step}-0-id": criterion.pk if step == "criteria" else question.pk,
            f"{step}-0-DELETE": "on",
        }

        response = pm_client.post(step_url(step, solicitation), data)

        assert response.status_code == HTTPStatus.FORBIDDEN
        assert list(solicitation.criteria.all()) == [criterion]
        assert list(solicitation.questions.all()) == [question]

    @pytest.mark.parametrize("step", STEPS)
    @pytest.mark.parametrize("status", [Solicitation.Status.CLOSED, Solicitation.Status.CANCELLED])
    @pytest.mark.parametrize("method", ["get", "post"])
    def test_finished_solicitations_are_not_editable(self, pm_client, program_manager_org, status, method, step):
        solicitation = SolicitationFactory(organization=program_manager_org, status=status)

        assert getattr(pm_client, method)(step_url(step, solicitation)).status_code == HTTPStatus.NOT_FOUND

    @pytest.mark.parametrize("step", STEPS)
    @pytest.mark.parametrize("method", ["get", "post"])
    def test_other_orgs_solicitation_not_found(self, pm_client, program_manager_org, method, step):
        solicitation = SolicitationFactory(organization__program_manager=True)
        url = reverse(f"solicitation:{step}", args=(program_manager_org.slug, solicitation.solicitation_id))

        assert getattr(pm_client, method)(url).status_code == HTTPStatus.NOT_FOUND

    @pytest.mark.parametrize("step", STEPS)
    @pytest.mark.parametrize("status", [Solicitation.Status.DRAFT, Solicitation.Status.ACTIVE])
    def test_steps_render(self, pm_client, program_manager_org, status, step):
        solicitation = SolicitationFactory(organization=program_manager_org, status=status)
        SolicitationQuestionFactory(solicitation=solicitation)

        assert pm_client.get(step_url(step, solicitation)).status_code == HTTPStatus.OK

    @pytest.mark.parametrize(
        "step, previous_step",
        [("details", None), ("criteria", "details"), ("questions", "criteria"), ("publish", "questions")],
    )
    def test_step_navigation(self, pm_client, draft, program_manager_org, step, previous_step):
        response = pm_client.get(step_url(step, draft))

        assert response.context["path"] == [
            {"title": "My solicitations", "url": reverse("solicitation:list", args=(program_manager_org.slug,))},
            {"title": draft.title},
        ]
        assert response.context.get("previous_step_url") == (previous_step and step_url(previous_step, draft))

    @pytest.mark.parametrize(
        "factory_kwargs, linked",
        [
            ({"status": Solicitation.Status.DRAFT}, {"details", "cancel", "reviewers"}),
            ({"status": Solicitation.Status.ACTIVE}, {"details", "cancel", "invitations", "close", "reviewers"}),
            (
                {"status": Solicitation.Status.ACTIVE, "public": True},
                {"details", "cancel", "invitations", "close", "reviewers"},
            ),
            ({"status": Solicitation.Status.CLOSED}, {"reviewers"}),
            ({"status": Solicitation.Status.CANCELLED}, set()),
            # Not editable until its review page moves it back to draft, but organizations can already be invited.
            ({"scheduled": True}, {"publish", "invitations", "reviewers"}),
        ],
    )
    def test_list_links(self, pm_client, program_manager_org, factory_kwargs, linked):
        solicitation = SolicitationFactory(organization=program_manager_org, **factory_kwargs)

        response = pm_client.get(reverse("solicitation:list", args=(program_manager_org.slug,)))

        content = response.content.decode()
        steps = ("details", "publish", "invitations", "cancel", "close", "reviewers")
        assert {step for step in steps if step_url(step, solicitation) in content} == linked

    def test_list_shows_the_go_live_date(self, pm_client, program_manager_org):
        solicitation = SolicitationFactory(organization=program_manager_org, scheduled=True)

        response = pm_client.get(reverse("solicitation:list", args=(program_manager_org.slug,)))

        assert f"Goes live {solicitation.go_live_date:%d %b %Y, %H:%M} UTC" in response.content.decode()

    def test_create_renders(self, pm_client, program_manager_org):
        response = pm_client.get(reverse("solicitation:create", args=(program_manager_org.slug,)))

        assert response.status_code == HTTPStatus.OK
        assert response.context["path"][-1] == {"title": "New solicitation"}


@pytest.mark.django_db
class TestSolicitationUnschedule:
    def test_moves_back_to_draft(self, pm_client, program_manager_org, program_manager_org_user_admin):
        solicitation = SolicitationFactory(organization=program_manager_org, scheduled=True)

        response = pm_client.post(step_url("unschedule", solicitation))

        solicitation.refresh_from_db()
        assert response.url == step_url("details", solicitation)
        assert (solicitation.status, solicitation.go_live_date, solicitation.modified_by) == (
            Solicitation.Status.DRAFT,
            None,
            program_manager_org_user_admin.email,
        )
        assert pm_client.get(step_url("criteria", solicitation)).status_code == HTTPStatus.OK

    @pytest.mark.parametrize(
        "factory_kwargs, own_org",
        [
            ({"status": Solicitation.Status.DRAFT}, True),
            ({"status": Solicitation.Status.ACTIVE}, True),
            ({"scheduled": True}, False),
        ],
    )
    def test_only_own_solicitations_not_yet_live(self, pm_client, program_manager_org, factory_kwargs, own_org):
        organization = program_manager_org if own_org else OrganizationFactory(program_manager=True)
        solicitation = SolicitationFactory(organization=organization, **factory_kwargs)
        # Always the PM's own org slug, so another org's solicitation is reached through this org's URLs.
        url = reverse("solicitation:unschedule", args=(program_manager_org.slug, solicitation.solicitation_id))

        assert pm_client.post(url).status_code == HTTPStatus.NOT_FOUND
        solicitation.refresh_from_db()
        assert solicitation.status == factory_kwargs.get("status", Solicitation.Status.SCHEDULED)


PARTICIPANT_FACTORIES = {"invitations": SolicitationInvitationFactory, "reviewers": SolicitationReviewerFactory}


@pytest.fixture
def solicitation(program_manager_org):
    return SolicitationFactory(organization=program_manager_org, status=Solicitation.Status.ACTIVE, public=False)


ACTIONS = {"close": Solicitation.Status.CLOSED, "cancel": Solicitation.Status.CANCELLED}


@pytest.mark.django_db
@pytest.mark.parametrize("action", ACTIONS)
class TestSolicitationClosure:
    @pytest.mark.parametrize(
        "status, allowed_actions",
        [
            # A draft was never open to applications, so it can only be cancelled.
            (Solicitation.Status.DRAFT, {"cancel"}),
            (Solicitation.Status.ACTIVE, {"close", "cancel"}),
            (Solicitation.Status.CLOSED, set()),
            (Solicitation.Status.CANCELLED, set()),
        ],
    )
    def test_transitions(
        self,
        pm_client,
        program_manager_org,
        program_manager_org_user_admin,
        action,
        status,
        allowed_actions,
    ):
        solicitation = SolicitationFactory(organization=program_manager_org, status=status)

        response = pm_client.post(
            step_url(action, solicitation), {"closure_reason": "Funding withdrawn"}, HTTP_HX_REQUEST="true"
        )

        solicitation.refresh_from_db()
        if action in allowed_actions:
            assert response.headers["HX-Redirect"] == reverse("solicitation:list", args=(program_manager_org.slug,))
            assert (solicitation.status, solicitation.closure_reason, solicitation.modified_by) == (
                ACTIONS[action],
                "Funding withdrawn",
                program_manager_org_user_admin.email,
            )
            assert pm_client.get(step_url("details", solicitation)).status_code == HTTPStatus.NOT_FOUND
        else:
            assert "This solicitation has changed." in response.content.decode()
            assert (solicitation.status, solicitation.closure_reason) == (status, "")

    @pytest.mark.parametrize("method", ["get", "post"])
    @pytest.mark.parametrize(
        "factory_kwargs",
        [{"status": Solicitation.Status.CLOSED}, {"status": Solicitation.Status.CANCELLED}, {"scheduled": True}],
    )
    def test_changed_solicitation_says_the_action_is_unavailable(
        self, pm_client, program_manager_org, action, method, factory_kwargs
    ):
        # Changed in another tab, whose page still offers the action: closed, cancelled, or a draft scheduled.
        solicitation = SolicitationFactory(organization=program_manager_org, **factory_kwargs)
        status = solicitation.status
        request = getattr(pm_client, method)
        data = {"closure_reason": "Funding withdrawn"} if method == "post" else None

        response = request(step_url(action, solicitation), data, HTTP_HX_REQUEST="true")

        assert response.status_code == HTTPStatus.OK
        assert "This solicitation has changed." in response.content.decode()
        solicitation.refresh_from_db()
        assert (solicitation.status, solicitation.closure_reason) == (status, "")

    def test_other_orgs_ended_solicitation_not_found(self, pm_client, program_manager_org, action):
        solicitation = SolicitationFactory(
            organization=OrganizationFactory(program_manager=True), status=Solicitation.Status.CLOSED
        )
        url = reverse(f"solicitation:{action}", args=(program_manager_org.slug, solicitation.solicitation_id))

        assert pm_client.get(url, HTTP_HX_REQUEST="true").status_code == HTTPStatus.NOT_FOUND

    @pytest.mark.parametrize("on_this_host", [True, False])
    def test_returns_to_the_next_url_only_on_this_host(self, pm_client, solicitation, action, on_this_host):
        directory_url = f"{reverse('organization_directory:solicitations')}?status=active"
        next_url = directory_url if on_this_host else "https://example.com/"

        response = pm_client.post(
            f"{step_url(action, solicitation)}?{urlencode({'next': next_url})}",
            {"closure_reason": "Funding withdrawn"},
            HTTP_HX_REQUEST="true",
        )

        list_url = reverse("solicitation:list", args=(solicitation.organization.slug,))
        assert response.headers["HX-Redirect"] == (directory_url if on_this_host else list_url)

    def test_form_only_renders_in_the_modal(self, pm_client, solicitation, action):
        url = step_url(action, solicitation)

        response = pm_client.get(url, HTTP_HX_REQUEST="true")
        assert response.status_code == HTTPStatus.OK
        # The row menu's link is boosted, which would otherwise put this URL in the address bar.
        assert response.headers["HX-Push-Url"] == "false"
        # A direct visit goes to the list page that hosts the modal.
        assert pm_client.get(url).url == reverse("solicitation:list", args=(solicitation.organization.slug,))

    def test_direct_visit_treats_next_as_a_url(self, pm_client, solicitation, action):
        # A relative `next` with no slash or dot is still a URL, not a route name.
        response = pm_client.get(f"{step_url(action, solicitation)}?next=solicitations")

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == "solicitations"

    @pytest.mark.parametrize(
        "switch_active, role, own_org",
        [(False, "admin", True), (True, "member", True), (True, "admin", False)],
    )
    def test_only_pm_admins_of_the_owning_org(self, client, program_manager_org, action, switch_active, role, own_org):
        organization = program_manager_org if own_org else OrganizationFactory(program_manager=True)
        solicitation = SolicitationFactory(organization=organization, status=Solicitation.Status.ACTIVE)
        client.force_login(MembershipFactory(organization=program_manager_org, role=role).user)
        # Always the PM's own org slug, so another org's solicitation is reached through this org's URLs.
        url = reverse(f"solicitation:{action}", args=(program_manager_org.slug, solicitation.solicitation_id))

        with override_switch(SOLICITATIONS, active=switch_active):
            response = client.post(url, {"closure_reason": "Funding withdrawn"})

        assert response.status_code == HTTPStatus.NOT_FOUND
        solicitation.refresh_from_db()
        assert solicitation.status == Solicitation.Status.ACTIVE

    def test_list_shows_the_reason(self, pm_client, program_manager_org, action):
        SolicitationFactory(
            organization=program_manager_org, status=ACTIONS[action], closure_reason="Funding withdrawn"
        )

        response = pm_client.get(reverse("solicitation:list", args=(program_manager_org.slug,)))

        assert "Funding withdrawn" in response.content.decode()


@pytest.fixture
def member(program_manager_org):
    return MembershipFactory(organization=program_manager_org, role="viewer").user


def sent_to(mock_send_mail):
    return sorted(call.kwargs["recipient_list"] for call in mock_send_mail.delay.call_args_list)


def assert_add_rejected(response, participants, expected_count, mock_send_mail):
    """The form came back with errors, and nothing was added or emailed."""
    assert response.status_code == HTTPStatus.OK
    assert response.context["form"].errors
    assert participants.count() == expected_count
    mock_send_mail.delay.assert_not_called()


@pytest.mark.django_db
class TestSolicitationInvitations:
    @pytest.mark.parametrize("public", [True, False])
    @pytest.mark.parametrize("scheduled", [False, True])
    def test_invite_creates_rows_and_emails_each_org(
        self,
        pm_client,
        solicitation,
        program_manager_org_user_admin,
        mock_send_mail,
        django_capture_on_commit_callbacks,
        public,
        scheduled,
    ):
        solicitation.public = public
        if scheduled:
            solicitation.status = Solicitation.Status.SCHEDULED
            solicitation.go_live_date = now() + timedelta(days=1)
        solicitation.save()
        invited_orgs = [MembershipFactory().organization for _ in range(2)]

        with django_capture_on_commit_callbacks(execute=True):
            response = pm_client.post(
                step_url("invitations", solicitation), {"organizations": [org.pk for org in invited_orgs]}
            )

        assert response.url == step_url("invitations", solicitation)
        invitations = SolicitationInvitation.objects.filter(solicitation=solicitation)
        assert {(i.organization, i.invited_by) for i in invitations} == {
            (org, program_manager_org_user_admin) for org in invited_orgs
        }
        # A scheduled solicitation's invitations are emailed when update_solicitation_statuses takes it live.
        assert sent_to(mock_send_mail) == (
            [] if scheduled else sorted(org.get_member_emails() for org in invited_orgs)
        )

    def test_hint_says_when_a_scheduled_solicitations_emails_go_out(self, pm_client, program_manager_org):
        solicitation = SolicitationFactory(organization=program_manager_org, scheduled=True)

        response = pm_client.get(step_url("invitations", solicitation))

        assert f"It goes live on {solicitation.go_live_date:%d %b %Y, %H:%M} UTC" in response.content.decode()

    @pytest.mark.parametrize(
        "factory_kwargs, linked_step",
        [({"status": Solicitation.Status.ACTIVE}, "details"), ({"scheduled": True}, "publish")],
    )
    def test_breadcrumb_links_to_the_solicitations_page(
        self, pm_client, program_manager_org, factory_kwargs, linked_step
    ):
        solicitation = SolicitationFactory(organization=program_manager_org, **factory_kwargs)

        response = pm_client.get(step_url("invitations", solicitation))

        assert response.context["path"][1]["url"] == step_url(linked_step, solicitation)

    def test_invite_email_links_to_the_solicitation(self, solicitation, mock_send_mail):
        invitation = SolicitationInvitationFactory(
            solicitation=solicitation, organization=MembershipFactory().organization
        )

        send_solicitation_invite_emails([invitation.pk])

        url = build_absolute_uri(None, reverse("marketplace:detail", args=[solicitation.solicitation_id]))
        email = mock_send_mail.delay.call_args.kwargs
        assert url.startswith("http")
        assert url in email["message"]
        assert f'href="{url}"' in email["html_message"]

    @pytest.mark.parametrize("already_invited", [True, False])
    def test_invite_rejects_invited_and_own_org(
        self, pm_client, solicitation, program_manager_org, mock_send_mail, already_invited
    ):
        if already_invited:
            organization = SolicitationInvitationFactory(solicitation=solicitation).organization
        else:
            organization = program_manager_org

        # A valid org alongside the rejected one is not invited either.
        data = {"organizations": [organization.pk, OrganizationFactory().pk]}
        response = pm_client.post(step_url("invitations", solicitation), data)

        assert_add_rejected(response, solicitation.invitations, int(already_invited), mock_send_mail)

    def test_list_shows_invitations_by_org_name(self, pm_client, solicitation):
        invitation = SolicitationInvitationFactory(solicitation=solicitation)
        uninvited = OrganizationFactory()

        response = pm_client.get(step_url("invitations", solicitation))

        [row] = response.context["table"].rows
        assert (row.record, row.get_cell("organization")) == (invitation, invitation.organization.name)
        choices = dict(response.context["form"].fields["organizations"].choices)
        assert choices[uninvited.pk] == uninvited.name


@pytest.mark.django_db
class TestSolicitationReviewers:
    @pytest.mark.parametrize("role", SolicitationReviewer.Role.values)
    def test_add_assigns_role_and_emails_each_person(
        self,
        pm_client,
        solicitation,
        program_manager_org_user_admin,
        member,
        mock_send_mail,
        django_capture_on_commit_callbacks,
        role,
    ):
        # The PM is a member too, so can take a role on their own solicitation.
        users = [member, program_manager_org_user_admin]

        with django_capture_on_commit_callbacks(execute=True):
            response = pm_client.post(
                step_url("reviewers", solicitation), {"users": [user.pk for user in users], "role": role}
            )

        assert response.url == step_url("reviewers", solicitation)
        assert {(a.user, a.role, a.invited_by) for a in solicitation.reviewer_assignments.all()} == {
            (user, role, program_manager_org_user_admin) for user in users
        }
        assert sent_to(mock_send_mail) == sorted([user.email] for user in users)

    @pytest.mark.parametrize("already_assigned", [True, False])
    def test_add_rejects_assigned_members_and_non_members(
        self, pm_client, solicitation, program_manager_org, member, mock_send_mail, already_assigned
    ):
        if already_assigned:
            SolicitationReviewerFactory(solicitation=solicitation, user=member)
            rejected = member
        else:
            rejected = MembershipFactory().user  # belongs to another organization

        # A valid member alongside the rejected one is not added either.
        valid = MembershipFactory(organization=program_manager_org).user
        data = {"users": [rejected.pk, valid.pk], "role": SolicitationReviewer.Role.REVIEWER}
        response = pm_client.post(step_url("reviewers", solicitation), data)

        assert_add_rejected(response, solicitation.reviewer_assignments, int(already_assigned), mock_send_mail)

    def test_list_shows_assignments_and_offers_other_members(self, pm_client, solicitation, member):
        assignment = SolicitationReviewerFactory(
            solicitation=solicitation, user=member, role=SolicitationReviewer.Role.OBSERVER
        )
        # Assigned on another solicitation only, so still offered here.
        unassigned = SolicitationReviewerFactory(
            user=MembershipFactory(organization=solicitation.organization).user
        ).user

        response = pm_client.get(step_url("reviewers", solicitation))

        [row] = response.context["table"].rows
        assert (row.record, row.get_cell("name"), row.get_cell("role")) == (assignment, member.name, "Observer")
        choices = dict(response.context["form"].fields["users"].choices)
        assert member.pk not in choices
        assert choices[unassigned.pk] == f"{unassigned.name} ({unassigned.email})"

    @pytest.mark.parametrize(
        "status, linked", [(Solicitation.Status.ACTIVE, True), (Solicitation.Status.CLOSED, False)]
    )
    def test_solicitation_crumb_links_to_details_only_while_editable(
        self, pm_client, program_manager_org, status, linked
    ):
        solicitation = SolicitationFactory(organization=program_manager_org, status=status)

        response = pm_client.get(step_url("reviewers", solicitation))

        assert response.context["path"][1].get("url") == (step_url("details", solicitation) if linked else None)

    @pytest.mark.parametrize(
        "role, email, subject",
        [
            (SolicitationReviewer.Role.REVIEWER, "reviewer@example.com", "Reviewer assignment: Malaria outreach"),
            (SolicitationReviewer.Role.OBSERVER, "observer@example.com", "Observer assignment: Malaria outreach"),
            # Nobody to write to.
            (SolicitationReviewer.Role.REVIEWER, None, None),
            (SolicitationReviewer.Role.REVIEWER, "", None),
        ],
    )
    def test_assignment_email(self, mock_send_mail, role, email, subject):
        assignment = SolicitationReviewerFactory(
            solicitation__title="Malaria outreach", user=UserFactory(email=email), role=role
        )

        send_reviewer_assignment_emails([assignment.pk])

        subjects = [call.kwargs["subject"] for call in mock_send_mail.delay.call_args_list]
        assert subjects == ([subject] if subject else [])
        assert sent_to(mock_send_mail) == ([[email]] if subject else [])
        if subject:
            solicitation = assignment.solicitation
            reviews_url = build_absolute_uri(
                None,
                reverse(
                    "solicitation_reviews:applications",
                    args=[solicitation.organization.slug, solicitation.solicitation_id],
                ),
            )
            sent = mock_send_mail.delay.call_args.kwargs
            assert reviews_url in sent["message"]
            assert reviews_url in sent["html_message"]


@pytest.mark.django_db
class TestSolicitationParticipants:
    """Behaviour the invitations and reviewers pages share."""

    @pytest.mark.parametrize("page", PARTICIPANT_FACTORIES)
    def test_delete_removes_selected_participants(self, pm_client, solicitation, page):
        removed, kept = PARTICIPANT_FACTORIES[page].create_batch(2, solicitation=solicitation)

        response = pm_client.post(step_url(f"delete_{page}", solicitation), {"ids": [removed.pk]})

        assert response.url == step_url(page, solicitation)
        assert list(type(kept).objects.filter(solicitation=solicitation)) == [kept]

    @pytest.mark.parametrize("page", PARTICIPANT_FACTORIES)
    @pytest.mark.parametrize("other_solicitation", [True, False])
    def test_delete_rejects_invalid_selection(self, pm_client, solicitation, page, other_solicitation):
        """Nothing selected, or an id from another solicitation, deletes nothing."""
        other = PARTICIPANT_FACTORIES[page]()
        data = {"ids": [other.pk]} if other_solicitation else {}

        response = pm_client.post(step_url(f"delete_{page}", solicitation), data)

        assert response.status_code == HTTPStatus.BAD_REQUEST
        assert type(other).objects.filter(pk=other.pk).exists()

    @pytest.mark.parametrize(
        "page, status, own_org, found",
        [
            # Organizations are invited only while the solicitation is open.
            ("invitations", Solicitation.Status.DRAFT, True, False),
            ("invitations", Solicitation.Status.CLOSED, True, False),
            ("invitations", Solicitation.Status.CANCELLED, True, False),
            ("invitations", Solicitation.Status.ACTIVE, False, False),
            # Reviewers are managed until the solicitation is cancelled.
            ("reviewers", Solicitation.Status.DRAFT, True, True),
            ("reviewers", Solicitation.Status.ACTIVE, True, True),
            ("reviewers", Solicitation.Status.CLOSED, True, True),
            ("reviewers", Solicitation.Status.CANCELLED, True, False),
            ("reviewers", Solicitation.Status.ACTIVE, False, False),
        ],
    )
    def test_only_own_manageable_solicitations(self, pm_client, program_manager_org, page, status, own_org, found):
        organization = program_manager_org if own_org else OrganizationFactory()
        solicitation = SolicitationFactory(organization=organization, status=status)
        participant = PARTICIPANT_FACTORIES[page](solicitation=solicitation)
        # Always the PM's own org slug, so another org's solicitation is reached through this org's URLs.
        url_args = (program_manager_org.slug, solicitation.solicitation_id)
        list_url = reverse(f"solicitation:{page}", args=url_args)
        delete_url = reverse(f"solicitation:delete_{page}", args=url_args)

        # An empty add re-renders the page with its errors.
        page_status = HTTPStatus.OK if found else HTTPStatus.NOT_FOUND
        assert pm_client.get(list_url).status_code == page_status
        assert pm_client.post(list_url, {}).status_code == page_status
        delete_status = HTTPStatus.FOUND if found else HTTPStatus.NOT_FOUND
        assert pm_client.post(delete_url, {"ids": [participant.pk]}).status_code == delete_status
        assert type(participant).objects.filter(pk=participant.pk).exists() is not found
