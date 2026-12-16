import datetime
import re

import pytest
from django.contrib.auth.models import AnonymousUser
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory
from django.urls import reverse
from django.utils.timezone import localdate, now
from waffle.testutils import override_switch

from commcare_connect.flags.switch_names import SOLICITATIONS
from commcare_connect.opportunity.models import Country
from commcare_connect.opportunity.tests.factories import DeliveryTypeFactory
from commcare_connect.solicitation.filters import MarketplaceFilterSet
from commcare_connect.solicitation.models import Solicitation, SolicitationApplication, SolicitationAttachment
from commcare_connect.solicitation.tests.factories import (
    SolicitationApplicationFactory,
    SolicitationEvaluationCriterionFactory,
    SolicitationFactory,
    SolicitationInvitationFactory,
    SolicitationQuestionFactory,
)
from commcare_connect.solicitation.tests.helpers import count_queries, work_in
from commcare_connect.users.tests.factories import MembershipFactory, OrganizationFactory
from commcare_connect.utils.test_utils import grant_all_org_access

pytestmark = pytest.mark.django_db

MARKETPLACE_URL = reverse("marketplace:list")
INVITED_URL = reverse("marketplace:invited")


def listed(**kwargs):
    return SolicitationFactory(status=Solicitation.Status.ACTIVE, public=True, **kwargs)


def in_days(days, hour=12, minute=0):
    day = localdate() + datetime.timedelta(days=days)
    return datetime.datetime.combine(day, datetime.time(hour, minute), tzinfo=datetime.UTC)


def marketplace_filter(data):
    request = RequestFactory().get(MARKETPLACE_URL)
    request.user = AnonymousUser()
    return MarketplaceFilterSet(data=data, queryset=Solicitation.objects.public(), request=request)


def custom_range(from_days, to_days):
    """The deadline filter's custom range, from and to these many days from today."""
    day = localdate()
    return {
        "deadline_range": "custom",
        "deadline_from": (day + datetime.timedelta(days=from_days)).isoformat(),
        "deadline_to": (day + datetime.timedelta(days=to_days)).isoformat(),
    }


@pytest.mark.parametrize("public", [True, False])
@pytest.mark.parametrize("status", Solicitation.Status)
def test_public_means_public_and_open(public, status):
    solicitation = SolicitationFactory(public=public, status=status, go_live_date=now())

    expected = public and status == Solicitation.Status.ACTIVE
    assert Solicitation.objects.public().filter(pk=solicitation.pk).exists() is expected


@pytest.mark.usefixtures("solicitations_on")
def test_logged_out_visitor_sees_only_public_solicitations(client):
    listed(title="Open public RFP")
    SolicitationFactory(status=Solicitation.Status.ACTIVE, public=False, title="Private RFP")
    SolicitationFactory(status=Solicitation.Status.CLOSED, public=True, title="Closed RFP")
    SolicitationFactory(public=True, title="Draft RFP")

    response = client.get(MARKETPLACE_URL)

    assert response.status_code == 200
    assert [solicitation.title for solicitation in response.context["solicitations"]] == ["Open public RFP"]


def test_switch_off_is_not_found(client):
    listed()

    with override_switch(SOLICITATIONS, active=False):
        assert client.get(MARKETPLACE_URL).status_code == 404


@pytest.mark.usefixtures("solicitations_on")
def test_logged_out_visitor_gets_no_sidebar(client):
    content = client.get(MARKETPLACE_URL).content.decode()

    assert 'alt="Compact Logo"' not in content
    # Nor the room the body leaves for it.
    assert re.search(r"hasSidebar:\s*false", content)


@pytest.mark.usefixtures("solicitations_on")
def test_queries_do_not_grow_with_the_number_of_cards(client):
    def card():
        # Every related row a card shows is set, so a missing select_related costs one query per card.
        listed(country=Country.objects.get(code="KEN"), delivery_type=DeliveryTypeFactory())

    card()
    count_queries(client, MARKETPLACE_URL)  # the first visit also saves the session and caches the switch
    one_card = count_queries(client, MARKETPLACE_URL)
    for _ in range(4):
        card()

    assert count_queries(client, MARKETPLACE_URL) == one_card


@pytest.mark.usefixtures("solicitations_on")
def test_cards_link_to_the_current_organizations_applications(client, org_user_admin, organization):
    applied, not_applied = listed(), listed()
    application = SolicitationApplicationFactory(
        solicitation=applied, organization=organization, status=SolicitationApplication.Status.SUBMITTED
    )
    SolicitationApplicationFactory(solicitation=not_applied, status=SolicitationApplication.Status.SUBMITTED)
    client.force_login(org_user_admin)

    content = client.get(MARKETPLACE_URL).content.decode()

    assert content.count("View application") == 1
    assert f'href="{application.applicant_url}"' in content


@pytest.mark.usefixtures("solicitations_on")
def test_cards_show_applications_to_staff_with_access_to_all_organizations(client, org_user_member, organization):
    # The same admin check as the detail and Apply pages, which let these staff apply.
    application = SolicitationApplicationFactory(
        solicitation=listed(), organization=organization, status=SolicitationApplication.Status.SUBMITTED
    )
    client.force_login(grant_all_org_access(org_user_member))

    assert f'href="{application.applicant_url}"' in client.get(MARKETPLACE_URL).content.decode()


@pytest.mark.usefixtures("solicitations_on")
@pytest.mark.parametrize(
    "status, label",
    [
        (SolicitationApplication.Status.DRAFT, "Continue application"),
        (SolicitationApplication.Status.SUBMITTED, "View application"),
    ],
)
def test_application_link_says_continue_for_a_draft(client, org_user_admin, organization, status, label):
    solicitation = listed()
    application = SolicitationApplicationFactory(solicitation=solicitation, organization=organization, status=status)
    client.force_login(org_user_admin)

    for url in (MARKETPLACE_URL, detail_url(solicitation)):
        content = client.get(url).content.decode()
        link = re.search(rf'href="{re.escape(application.applicant_url)}">(.*?)</a>', content, re.DOTALL)
        assert link.group(1).strip() == label


@pytest.mark.usefixtures("solicitations_on")
def test_only_admins_see_their_organizations_application(client, org_user_member, organization):
    # Only admins can open the application, so a link would lead members nowhere.
    solicitation = listed()
    SolicitationApplicationFactory(
        solicitation=solicitation, organization=organization, status=SolicitationApplication.Status.SUBMITTED
    )
    client.force_login(org_user_member)

    card = client.get(MARKETPLACE_URL).content.decode()
    detail = client.get(detail_url(solicitation)).content.decode()

    assert "View application" not in card
    assert "View application" not in detail


@pytest.mark.usefixtures("solicitations_on")
def test_queries_do_not_grow_with_the_number_of_applications(client, org_user_admin, organization):
    client.force_login(org_user_admin)

    def applied_card():
        SolicitationApplicationFactory(solicitation=listed(), organization=organization)

    applied_card()
    count_queries(client, MARKETPLACE_URL)
    one_card = count_queries(client, MARKETPLACE_URL)
    for _ in range(4):
        applied_card()

    assert count_queries(client, MARKETPLACE_URL) == one_card


@pytest.fixture
def catalogue():
    """Listed solicitations that differ in every filtered field, keyed by when their deadline is."""
    kenya, uganda, nigeria = (Country.objects.get(code=code) for code in ("KEN", "UGA", "NGA"))
    rfp, eoi = Solicitation.Type.RFP, Solicitation.Type.EOI
    fields = {"soon": (rfp, kenya, 10), "later": (eoi, uganda, 60), "far": (rfp, nigeria, 150)}
    return {
        name: listed(
            type=kind, country=country, delivery_type=DeliveryTypeFactory(), application_deadline=in_days(days)
        )
        for name, (kind, country, days) in fields.items()
    }


@pytest.mark.parametrize(
    "data, expected",
    [
        (lambda c: {}, {"soon", "later", "far"}),
        (lambda c: {"type": "eoi"}, {"later"}),
        (lambda c: {"country": ["KEN"]}, {"soon"}),
        (lambda c: {"country": ["KEN", "NGA"]}, {"soon", "far"}),
        (lambda c: {"delivery_type": [c["soon"].delivery_type_id]}, {"soon"}),
        (lambda c: {"delivery_type": [c["soon"].delivery_type_id, c["far"].delivery_type_id]}, {"soon", "far"}),
        (lambda c: {"deadline_range": "next_30_days"}, {"soon"}),
        (lambda c: {"deadline_range": "next_3_months"}, {"soon", "later"}),
        (lambda c: {"deadline_range": "next_6_months"}, {"soon", "later", "far"}),
        (lambda c: custom_range(30, 90), {"later"}),
        (lambda c: {"type": "rfp", "deadline_range": "next_3_months"}, {"soon"}),
    ],
)
def test_each_filter_narrows_the_results(catalogue, data, expected):
    filterset = marketplace_filter(data(catalogue))

    assert filterset.is_valid(), filterset.errors
    assert set(filterset.qs) == {catalogue[name] for name in expected}


@pytest.mark.parametrize(
    "data, field",
    [
        # Malawi has no listed solicitation, as for a saved link whose solicitation has since closed.
        ({"country": ["MWI"]}, "country"),
        # To before From.
        (custom_range(9, 2), "deadline"),
    ],
)
def test_invalid_filter_is_an_error(catalogue, data, field):
    filterset = marketplace_filter(data)

    assert not filterset.is_valid()
    assert field in filterset.errors


@pytest.mark.parametrize(
    "deadline",
    [in_days(30, hour=0, minute=30), in_days(40, hour=23, minute=59)],
    ids=["early on the first day", "late on the last day"],
)
def test_custom_deadline_range_takes_in_the_whole_of_both_days(deadline):
    solicitation = listed(application_deadline=deadline)

    filterset = marketplace_filter(custom_range(30, 40))

    assert list(filterset.qs) == [solicitation]


def test_choices_come_only_from_listed_solicitations():
    shown, private, closed, draft = DeliveryTypeFactory.create_batch(4)
    listed(country=Country.objects.get(code="KEN"), delivery_type=shown)
    SolicitationFactory(
        status=Solicitation.Status.ACTIVE, public=False, country=Country.objects.get(code="UGA"), delivery_type=private
    )
    SolicitationFactory(
        status=Solicitation.Status.CLOSED, public=True, country=Country.objects.get(code="NGA"), delivery_type=closed
    )
    SolicitationFactory(public=True, country=Country.objects.get(code="MWI"), delivery_type=draft)

    form = marketplace_filter({}).form

    assert [country.code for country in form.fields["country"].queryset] == ["KEN"]
    assert list(form.fields["delivery_type"].queryset) == [shown]


def test_filter_with_no_options_is_left_out():
    listed(country=None, delivery_type=None)

    assert list(marketplace_filter({}).form.fields) == ["type", "deadline"]


def test_value_submitted_for_a_filter_with_no_options_is_refused():
    # A saved link from when Kenya had a listed solicitation; the one listed now has no country.
    listed(country=None)

    filterset = marketplace_filter({"country": ["KEN"]})

    assert not filterset.is_valid()
    assert "country" in filterset.errors


@pytest.mark.usefixtures("solicitations_on")
def test_invalid_filter_shows_why_the_list_is_empty(client, catalogue):
    response = client.get(MARKETPLACE_URL, custom_range(9, 2))

    assert list(response.context["solicitations"]) == []
    assert "The From date must be on or before the To date." in response.content.decode()


@pytest.mark.usefixtures("solicitations_on")
@pytest.mark.parametrize(
    "params, applied",
    [
        ({}, False),
        ({"page": "1"}, False),
        # Picked "Custom range" but gave no dates, so nothing is narrowed.
        ({"deadline_range": "custom"}, False),
        ({"type": "rfp"}, True),
        ({"country": ["KEN", ""]}, True),
        # Refused, which empties the list.
        ({"country": ["MWI"]}, True),
    ],
)
def test_clear_filters_shows_only_when_filters_apply(client, catalogue, params, applied):
    response = client.get(MARKETPLACE_URL, params)

    assert response.context["filters_applied"] is applied


@pytest.mark.usefixtures("solicitations_on")
def test_every_filter_label_points_at_its_input(client, catalogue):
    content = client.get(MARKETPLACE_URL).content.decode()

    for label_for in re.findall(r'<label class="title-sm"\s+for="([^"]*)"', content):
        assert f'id="{label_for}"' in content, label_for


@pytest.mark.usefixtures("solicitations_on")
def test_page_links_keep_the_filters(client):
    for _ in range(13):
        listed(type=Solicitation.Type.EOI)

    response = client.get(MARKETPLACE_URL, {"type": "eoi"})

    assert response.context["page_obj"].paginator.num_pages == 2
    assert 'href="?type=eoi&amp;page=2"' in response.content.decode()


@pytest.mark.usefixtures("solicitations_on")
@pytest.mark.parametrize("has_org", [True, False], ids=["with an organization", "without an organization"])
def test_sidebar_links_logged_in_users_to_the_marketplace(client, request, has_org):
    user = request.getfixturevalue("org_user_member" if has_org else "user")
    client.force_login(user)

    content = client.get(MARKETPLACE_URL).content.decode()

    assert f'href="{MARKETPLACE_URL}"' in content


@pytest.mark.parametrize("switch_on", [True, False])
def test_sidebar_marketplace_link_follows_the_switch(client, organization, org_user_member, switch_on):
    client.force_login(org_user_member)

    with override_switch(SOLICITATIONS, active=switch_on):
        content = client.get(reverse("opportunity:list", args=(organization.slug,))).content.decode()

    assert (f'href="{MARKETPLACE_URL}"' in content) is switch_on


def private(**kwargs):
    return SolicitationFactory(status=Solicitation.Status.ACTIVE, public=False, **kwargs)


def detail_url(solicitation):
    return reverse("marketplace:detail", args=[solicitation.solicitation_id])


@pytest.mark.usefixtures("solicitations_on")
def test_detail_shows_scope_but_not_questions_or_criteria(client):
    solicitation = listed(description="Reach 5,000 households.")
    SolicitationQuestionFactory(solicitation=solicitation, text="Describe your team")
    SolicitationEvaluationCriterionFactory(solicitation=solicitation, label="Past performance")

    response = client.get(detail_url(solicitation))

    content = response.content.decode()
    assert response.status_code == 200
    assert "Reach 5,000 households." in content
    assert "Describe your team" not in content
    assert "Past performance" not in content


@pytest.mark.usefixtures("solicitations_on")
def test_detail_offers_apply_before_the_organization_applies(client, org_user_admin, organization):
    solicitation = listed(type=Solicitation.Type.RFP)
    client.force_login(org_user_admin)

    assert ">Submit proposal</a>" in client.get(detail_url(solicitation)).content.decode()


@pytest.mark.usefixtures("solicitations_on")
@pytest.mark.parametrize(
    "status",
    [
        SolicitationApplication.Status.DRAFT,
        SolicitationApplication.Status.SUBMITTED,
        SolicitationApplication.Status.WITHDRAWN,
    ],
)
def test_detail_links_to_the_application_once_the_organization_applies(client, org_user_admin, organization, status):
    solicitation = listed(type=Solicitation.Type.RFP)
    application = SolicitationApplicationFactory(solicitation=solicitation, organization=organization, status=status)
    client.force_login(org_user_admin)

    content = client.get(detail_url(solicitation)).content.decode()

    assert ">Submit proposal</a>" not in content
    assert application.applicant_url in content
    assert re.search(rf'<span class="badge[^"]*">{status.label}</span>', content)


def apply_href(solicitation):
    return f'href="{solicitation.apply_url()}"'


@pytest.mark.usefixtures("solicitations_on")
def test_apply_is_hidden_until_the_user_switches_to_an_organization_that_has_not_applied(
    client, org_user_admin, organization
):
    solicitation = listed()
    SolicitationApplicationFactory(
        solicitation=solicitation, organization=organization, status=SolicitationApplication.Status.SUBMITTED
    )
    other = MembershipFactory(user=org_user_admin, role="admin").organization
    client.force_login(org_user_admin)
    work_in(client, organization)

    assert ">Submit proposal</a>" not in client.get(detail_url(solicitation)).content.decode()

    work_in(client, other)

    assert apply_href(solicitation) in client.get(detail_url(solicitation)).content.decode()


@pytest.mark.usefixtures("solicitations_on")
def test_detail_ignores_applications_from_the_users_other_organizations(client, org_user_admin, organization):
    # Like the cards, the detail page is about the organization the user is working in.
    solicitation = listed()
    other = MembershipFactory(user=org_user_admin, role="admin").organization
    SolicitationApplicationFactory(solicitation=solicitation, organization=other)
    content = detail_content(client, user=org_user_admin, organization=organization, solicitation=solicitation)

    assert "Continue application" not in content
    assert ">Draft</span>" not in content
    assert apply_href(solicitation) in content


def detail_content(client, *, user, organization, solicitation):
    """The detail page's HTML for ``user`` working in ``organization``."""
    client.force_login(user)
    work_in(client, organization)
    return client.get(detail_url(solicitation)).content.decode()


@pytest.mark.usefixtures("solicitations_on")
def test_apply_asks_logged_out_visitors_to_log_in_then_pick(client):
    solicitation = listed()

    content = client.get(detail_url(solicitation)).content.decode()

    assert apply_href(solicitation) in content


@pytest.mark.parametrize(
    "solicitation_type, label",
    [(Solicitation.Type.RFP, "Submit proposal"), (Solicitation.Type.EOI, "Express interest")],
)
def test_apply_label_is_named_for_the_type(solicitation_type, label):
    assert Solicitation(type=solicitation_type).apply_label == label


def invite(solicitation, organization, invited):
    """Invites ``organization`` to ``solicitation``, or another organization when ``invited`` is False."""
    SolicitationInvitationFactory(
        solicitation=solicitation, organization=organization if invited else OrganizationFactory()
    )


@pytest.mark.usefixtures("solicitations_on")
@pytest.mark.parametrize("invited, status_code", [(True, 200), (False, 404)])
def test_private_detail_is_only_for_members_of_invited_organizations(
    client, org_user_member, organization, invited, status_code
):
    solicitation = private()
    invite(solicitation, organization, invited)
    client.force_login(org_user_member)

    assert client.get(detail_url(solicitation)).status_code == status_code


@pytest.mark.usefixtures("solicitations_on")
def test_private_detail_is_found_by_members_of_the_posting_organization(client, org_user_member, organization):
    solicitation = private(organization=organization)
    SolicitationInvitationFactory(solicitation=solicitation)
    client.force_login(org_user_member)

    response = client.get(detail_url(solicitation))
    attachment_response = client.get(attachment_url(attachment_for(solicitation)))

    assert (response.status_code, attachment_response.status_code) == (200, 200)


@pytest.mark.usefixtures("solicitations_on")
def test_private_detail_is_not_found_logged_out(client):
    solicitation = private()
    SolicitationInvitationFactory(solicitation=solicitation)

    assert client.get(detail_url(solicitation)).status_code == 404


@pytest.mark.usefixtures("solicitations_on")
def test_cards_link_to_the_detail(client):
    solicitation = listed()

    assert detail_url(solicitation) in client.get(MARKETPLACE_URL).content.decode()


def attachment_for(solicitation):
    return SolicitationAttachment.objects.create(
        solicitation=solicitation, file=SimpleUploadedFile("scope.pdf", b"%PDF"), filename="Scope of work.pdf"
    )


def attachment_url(attachment):
    return reverse("marketplace:attachment", args=[attachment.solicitation.solicitation_id, attachment.pk])


@pytest.mark.usefixtures("solicitations_on")
def test_detail_shows_budget_deadline_and_attachments(client):
    solicitation = listed(budget_min=10_000, budget_max=50_000, application_deadline=in_days(10, hour=9))
    attachment = attachment_for(solicitation)

    content = client.get(detail_url(solicitation)).content.decode()

    assert "10,000 – 50,000" in content
    assert in_days(10, hour=9).strftime("%-d %b %Y, 09:00") in content
    assert attachment_url(attachment) in content


@pytest.mark.usefixtures("solicitations_on")
def test_attachment_downloads_through_the_app(client):
    attachment = attachment_for(listed())

    response = client.get(attachment_url(attachment))

    assert response.status_code == 200
    assert b"".join(response.streaming_content) == b"%PDF"
    assert 'filename="Scope of work.pdf"' in response["Content-Disposition"]


@pytest.mark.usefixtures("solicitations_on")
@pytest.mark.parametrize("invited, status_code", [(True, 200), (False, 404)])
def test_private_attachment_is_only_for_members_of_invited_organizations(
    client, org_user_member, organization, invited, status_code
):
    attachment = attachment_for(private())
    invite(attachment.solicitation, organization, invited)
    client.force_login(org_user_member)

    response = client.get(attachment_url(attachment))

    assert response.status_code == status_code


NOT_OPEN = [
    pytest.param({"status": Solicitation.Status.DRAFT}, id="draft"),
    pytest.param({"status": Solicitation.Status.CLOSED}, id="closed"),
    pytest.param({"status": Solicitation.Status.CANCELLED}, id="cancelled"),
]


@pytest.mark.usefixtures("solicitations_on")
@pytest.mark.parametrize("fields", NOT_OPEN)
def test_detail_of_a_solicitation_that_is_not_open_is_not_found(client, fields):
    solicitation = SolicitationFactory(public=True, **fields)

    assert client.get(detail_url(solicitation)).status_code == 404


@pytest.mark.usefixtures("solicitations_on")
@pytest.mark.parametrize("fields", NOT_OPEN)
def test_attachment_of_a_solicitation_that_is_not_open_is_not_found(client, fields):
    attachment = attachment_for(SolicitationFactory(public=True, **fields))

    assert client.get(attachment_url(attachment)).status_code == 404


@pytest.mark.usefixtures("solicitations_on")
def test_attachment_under_another_solicitation_is_not_found(client):
    attachment = attachment_for(private())
    url = reverse("marketplace:attachment", args=[listed().solicitation_id, attachment.pk])

    assert client.get(url).status_code == 404


@pytest.mark.usefixtures("solicitations_on")
def test_private_attachment_is_not_found_logged_out(client):
    attachment = attachment_for(private())
    SolicitationInvitationFactory(solicitation=attachment.solicitation)

    assert client.get(attachment_url(attachment)).status_code == 404


def test_detail_and_attachment_are_not_found_with_the_switch_off(client):
    attachment = attachment_for(listed())

    with override_switch(SOLICITATIONS, active=False):
        assert client.get(detail_url(attachment.solicitation)).status_code == 404
        assert client.get(attachment_url(attachment)).status_code == 404


@pytest.mark.usefixtures("solicitations_on")
def test_attachment_missing_from_storage_is_not_found(client):
    attachment = attachment_for(listed())
    attachment.file.storage.delete(attachment.file.name)

    assert client.get(attachment_url(attachment)).status_code == 404


def invited_titles(client, **params):
    response = client.get(INVITED_URL, params)
    return [solicitation.title for solicitation in response.context["solicitations"]]


@pytest.mark.usefixtures("solicitations_on")
def test_invited_tab_lists_only_open_solicitations_the_organization_was_invited_to(
    client, org_user_member, organization
):
    for solicitation in [
        private(title="Invited"),
        SolicitationFactory(status=Solicitation.Status.CLOSED, public=False, title="Invited, closed"),
        listed(title="Invited, public"),
    ]:
        invite(solicitation, organization, invited=True)
    invite(private(title="Not invited"), organization, invited=False)
    private(title="Posted by us", organization=organization)
    client.force_login(org_user_member)

    assert invited_titles(client) == ["Invited", "Invited, public"]


@pytest.mark.usefixtures("solicitations_on")
def test_invited_tab_covers_every_organization_the_user_belongs_to(client, org_user_member, organization):
    other_organization = OrganizationFactory()
    MembershipFactory(user=org_user_member, organization=other_organization, role="member")
    for days, org in [(10, organization), (20, other_organization)]:
        invite(private(title=f"For {org.name}", application_deadline=in_days(days)), org, invited=True)
    client.force_login(org_user_member)

    assert invited_titles(client) == [f"For {organization.name}", f"For {other_organization.name}"]


@pytest.mark.usefixtures("solicitations_on")
def test_tabs_count_open_and_invited_solicitations(client, org_user_member, organization):
    listed()
    listed()
    invite(private(), organization, invited=True)
    client.force_login(org_user_member)

    for url in [MARKETPLACE_URL, INVITED_URL]:
        assert client.get(url).context["tab_counts"] == {"public": 2, "invited": 1}


@pytest.mark.usefixtures("solicitations_on")
def test_logged_out_visitor_gets_only_the_open_tab(client):
    listed()

    response = client.get(MARKETPLACE_URL)

    assert response.context["tab_counts"] == {"public": 1}
    assert INVITED_URL not in response.content.decode()


@pytest.mark.usefixtures("solicitations_on")
def test_invited_tab_sends_logged_out_visitors_to_log_in(client):
    response = client.get(INVITED_URL)

    assert response.status_code == 302
    assert response.url.startswith(reverse("account_login"))


@pytest.mark.usefixtures("solicitations_on")
@pytest.mark.parametrize("data, expected", [({}, ["RFP"]), ({"type": "eoi"}, []), ({"type": "bogus"}, [])])
def test_filters_narrow_the_invited_tab(client, org_user_member, organization, data, expected):
    invite(private(title="RFP", type=Solicitation.Type.RFP), organization, invited=True)
    client.force_login(org_user_member)

    assert invited_titles(client, **data) == expected


@pytest.mark.usefixtures("solicitations_on")
@pytest.mark.parametrize(
    "data, count", [({}, 0), ({"type": "rfp"}, 1), ({"type": "rfp", "deadline_range": "next_30_days"}, 2)]
)
def test_filter_button_counts_the_filters_applied(client, data, count):
    listed()

    assert client.get(MARKETPLACE_URL, data).context["filters_applied_count"] == count


def test_choices_include_private_solicitations_the_user_was_invited_to(rf, org_user_member, organization):
    invited, other = DeliveryTypeFactory.create_batch(2)
    invite(private(delivery_type=invited), organization, invited=True)
    invite(private(delivery_type=other), organization, invited=False)
    request = rf.get(MARKETPLACE_URL)
    request.user = org_user_member

    form = MarketplaceFilterSet(data={}, queryset=Solicitation.objects.public(), request=request).form

    assert list(form.fields["delivery_type"].queryset) == [invited]


@pytest.mark.usefixtures("solicitations_on")
def test_queries_do_not_grow_with_the_number_of_invited_cards(client, org_user_member, organization):
    client.force_login(org_user_member)

    def card():
        solicitation = private(country=Country.objects.get(code="KEN"), delivery_type=DeliveryTypeFactory())
        invite(solicitation, organization, invited=True)

    card()
    count_queries(client, INVITED_URL)
    one_card = count_queries(client, INVITED_URL)
    for _ in range(4):
        card()

    assert count_queries(client, INVITED_URL) == one_card


@pytest.mark.usefixtures("solicitations_on")
def test_posting_organization_is_not_offered_apply(client, org_user_admin, organization):
    solicitation = listed(organization=organization)
    content = detail_content(client, user=org_user_admin, organization=organization, solicitation=solicitation)

    assert str(solicitation.apply_label) not in content


@pytest.mark.usefixtures("solicitations_on")
def test_members_who_are_not_admins_are_not_offered_apply(client, org_user_member, organization):
    solicitation = listed()
    content = detail_content(client, user=org_user_member, organization=organization, solicitation=solicitation)

    assert apply_href(solicitation) not in content


@pytest.mark.usefixtures("solicitations_on")
def test_uninvited_organization_is_not_offered_apply_to_a_private_solicitation(client, org_user_admin, organization):
    # The user sees the solicitation through another of their organizations, which was invited.
    solicitation = private()
    invite(solicitation, MembershipFactory(user=org_user_admin, role="member").organization, invited=True)
    content = detail_content(client, user=org_user_admin, organization=organization, solicitation=solicitation)

    assert apply_href(solicitation) not in content
