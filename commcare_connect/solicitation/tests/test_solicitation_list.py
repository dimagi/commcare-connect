"""The filters on a program manager's "My solicitations" list."""

import datetime
import re

import pytest
from django.urls import reverse
from django.utils.timezone import localdate

from commcare_connect.solicitation.filters import SolicitationFilterSet
from commcare_connect.solicitation.models import Solicitation
from commcare_connect.solicitation.tests.factories import SolicitationFactory

pytestmark = pytest.mark.django_db

Status, Type = Solicitation.Status, Solicitation.Type


def in_days(days):
    day = localdate() + datetime.timedelta(days=days)
    return datetime.datetime.combine(day, datetime.time(12), tzinfo=datetime.UTC)


def list_url(org):
    return reverse("solicitation:list", args=(org.slug,))


@pytest.fixture
def catalogue(program_manager_org):
    """One solicitation of each kind the filters tell apart, keyed by name."""
    fields = {
        "draft_rfp": dict(status=Status.DRAFT, type=Type.RFP, public=True, days=10, title="Malaria outreach"),
        "active_eoi": dict(status=Status.ACTIVE, type=Type.EOI, public=False, days=60, title="Nutrition partners"),
        "closed_rfp": dict(status=Status.CLOSED, type=Type.RFP, public=False, days=-20, title="Malaria mapping"),
        "cancelled_eoi": dict(status=Status.CANCELLED, type=Type.EOI, public=True, days=150, title="TB screening"),
        "scheduled_rfp": dict(
            status=Status.SCHEDULED,
            type=Type.RFP,
            public=True,
            days=200,
            title="CHW training",
            go_live_date=in_days(7),
        ),
    }
    return {
        name: SolicitationFactory(
            organization=program_manager_org, application_deadline=in_days(values.pop("days")), **values
        )
        for name, values in fields.items()
    }


def solicitation_filter(data, org):
    return SolicitationFilterSet(data=data, queryset=Solicitation.objects.filter(organization=org))


@pytest.mark.parametrize(
    "data, expected",
    [
        ({}, {"draft_rfp", "active_eoi", "closed_rfp", "cancelled_eoi", "scheduled_rfp"}),
        ({"status": ["draft"]}, {"draft_rfp"}),
        ({"status": ["closed", "cancelled"]}, {"closed_rfp", "cancelled_eoi"}),
        ({"status": ["scheduled"]}, {"scheduled_rfp"}),
        ({"type": "eoi"}, {"active_eoi", "cancelled_eoi"}),
        ({"visibility": "public"}, {"draft_rfp", "cancelled_eoi", "scheduled_rfp"}),
        ({"visibility": "private"}, {"active_eoi", "closed_rfp"}),
        ({"deadline_range": "next_30_days"}, {"draft_rfp"}),
        ({"deadline_range": "next_3_months"}, {"draft_rfp", "active_eoi"}),
        ({"deadline_range": "next_6_months"}, {"draft_rfp", "active_eoi", "cancelled_eoi"}),
        (
            {"deadline_range": "custom", "deadline_from": str(in_days(-30).date()), "deadline_to": ""},
            {"draft_rfp", "active_eoi", "closed_rfp", "cancelled_eoi", "scheduled_rfp"},
        ),
        ({"search": "malaria"}, {"draft_rfp", "closed_rfp"}),
        ({"search": "MAPPING"}, {"closed_rfp"}),
        ({"type": "rfp", "visibility": "private", "search": "malaria"}, {"closed_rfp"}),
        ({"status": ["draft", "active"], "type": "eoi"}, {"active_eoi"}),
    ],
)
def test_each_filter_narrows_the_results(catalogue, program_manager_org, data, expected):
    filterset = solicitation_filter(data, program_manager_org)

    assert filterset.is_valid(), filterset.errors
    assert set(filterset.qs) == {catalogue[name] for name in expected}


def test_status_offers_every_status(program_manager_org):
    form = solicitation_filter({}, program_manager_org).form

    assert [value for value, _label in form.fields["status"].choices] == list(Status.values)


def test_deadline_offers_only_future_ranges(program_manager_org):
    form = solicitation_filter({}, program_manager_org).form

    presets = [value for value, _label in form.fields["deadline"].fields[0].choices]
    assert presets == ["", "next_30_days", "next_3_months", "next_6_months", "custom"]


class TestListView:
    @pytest.fixture(autouse=True)
    def _login(self, pm_client):
        self.client = pm_client

    def test_unfiltered_list_is_every_solicitation_newest_first(self, catalogue, program_manager_org):
        response = self.client.get(list_url(program_manager_org))

        rows = list(response.context["table"].data)
        assert rows == sorted(catalogue.values(), key=lambda s: s.date_created, reverse=True)
        assert response.context["filters_applied"] is False

    def test_filters_stay_within_the_organization(self, catalogue, program_manager_org):
        SolicitationFactory(title="Malaria elsewhere", status=Status.DRAFT)  # another organization's

        response = self.client.get(list_url(program_manager_org), {"search": "malaria"})

        assert set(response.context["table"].data) == {catalogue["draft_rfp"], catalogue["closed_rfp"]}

    @pytest.mark.parametrize(
        "params, applied_count",
        [({}, 0), ({"type": "rfp"}, 1), ({"search": "malaria", "status": ["draft"]}, 2)],
    )
    def test_clear_filters_is_disabled_until_a_filter_applies(
        self, catalogue, program_manager_org, params, applied_count
    ):
        response = self.client.get(list_url(program_manager_org), params)

        clear = re.search(r'<span id="clear-filters">(.*?)</span>', response.content.decode(), re.S).group(1)
        assert response.context["filters_applied_count"] == applied_count
        assert ("disabled" in clear) is not bool(applied_count)
        assert (f'href="{list_url(program_manager_org)}"' in clear) is bool(applied_count)

    @pytest.mark.parametrize(
        "params, empty_text",
        [
            ({}, "No solicitations yet."),
            ({"search": "nothing like this"}, "No solicitations match these filters."),
            ({"status": ["bogus"]}, "These filters can't be applied."),
        ],
    )
    def test_empty_list_says_why(self, program_manager_org, params, empty_text):
        response = self.client.get(list_url(program_manager_org), params)

        assert empty_text in response.context["table"].empty_text

    def test_filters_keep_the_sort_and_page_size(self, program_manager_org):
        content = self.client.get(list_url(program_manager_org), {"sort": "title", "page_size": "50"}).content.decode()

        form = re.search(r"<form[^>]*hx-trigger=[^>]*>(.*?)</form>", content, re.S).group(1)
        assert '<input type="hidden" name="sort" value="title">' in form
        assert '<input type="hidden" name="page_size" value="50">' in form

    def test_every_filter_is_in_the_title_bar_and_applies_on_change(self, program_manager_org):
        content = self.client.get(list_url(program_manager_org)).content.decode()

        form = re.search(r"<form[^>]*hx-trigger=[^>]*>(.*?)</form>", content, re.S)
        assert 'hx-target="#solicitation-table"' in form.group(0)
        for name in ["search", "status", "type", "visibility", "deadline_range"]:
            assert f'name="{name}"' in form.group(1), name

    def test_every_filter_label_points_at_its_input(self, catalogue, program_manager_org):
        content = self.client.get(list_url(program_manager_org)).content.decode()

        # Crispy gives a group of inputs (the status checkboxes, the deadline's range and dates) a label with an
        # empty `for`, so only labels that name an input are checked.
        for label_for in re.findall(r'<label[^>]*\sfor="([^"]+)"', content):
            assert f'id="{label_for}"' in content, label_for
