import datetime
from decimal import Decimal
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

import pytest
from django.test import RequestFactory
from django.test.signals import template_rendered
from django.utils.html import strip_tags
from django_tables2 import RequestConfig

from commcare_connect.opportunity.helpers import WorkerDelivery, get_worker_tasks_base_queryset
from commcare_connect.opportunity.models import (
    AssignedTaskStatus,
    CompletedWork,
    ExchangeRate,
    Opportunity,
    OpportunityAccess,
    PaymentUnit,
    PaymentUnitRate,
    PayRateStatus,
)
from commcare_connect.opportunity.models.payment_units import PayRateEdit
from commcare_connect.opportunity.tables import (
    OpportunityTable,
    PaymentUnitTable,
    ProgramManagerOpportunityTable,
)
from commcare_connect.opportunity.tables.invoices import (
    InvoiceDeliveriesTable,
    InvoiceLineItemsTable,
    PaymentInvoiceTable,
)
from commcare_connect.opportunity.tables.pay_rates import PayRateEditRow, PayRateHistoryTable, PayRateRow
from commcare_connect.opportunity.tables.worker import WorkerDeliveryTable, WorkerTasksTable
from commcare_connect.opportunity.tests.factories import (
    AssignedTaskFactory,
    OpportunityAccessFactory,
    PaymentInvoiceFactory,
    PaymentUnitFactory,
    TaskTypeFactory,
    UserInviteFactory,
)
from commcare_connect.opportunity.utils.invoice_line_items import LineItem, Money, WorkPayRow
from commcare_connect.organization.models import UserOrganizationMembership
from commcare_connect.users.models import User
from commcare_connect.utils.test_utils import make_membership, make_request

Role = UserOrganizationMembership.Role


@pytest.mark.parametrize("show_org", [False, True])
def test_invoice_line_items_table_org_column_visibility(show_org):
    table = InvoiceLineItemsTable("KES", [], show_org=show_org)
    visible = [column.name for column in table.columns]
    assert ("flw_amount_local" in visible) is show_org
    assert ("org_amount_local" in visible) is show_org
    assert "total_amount_local" in visible
    assert table.columns["total_amount_local"].column.verbose_name == "Total Pay (KES)"
    if show_org:
        assert table.columns["flw_amount_local"].column.verbose_name == "FLW Pay (KES)"
        assert table.columns["org_amount_local"].column.verbose_name == "Org Pay (KES)"


@pytest.mark.parametrize("is_program_manager", [False, True])
def test_payment_unit_table_shows_pay_columns_to_everyone(is_program_manager):
    table = PaymentUnitTable([], org_slug="org", is_program_manager=is_program_manager)
    visible = [column.name for column in table.columns]
    assert "amount" in visible
    assert "org_amount" in visible


@pytest.mark.django_db
def test_payment_unit_table_shows_the_active_pay_rate():
    unit = PaymentUnitFactory(amount=4, org_amount=1)
    unit.pay_rates.update(flw_amount=7, org_amount=3)

    (row,) = PaymentUnitTable([unit], org_slug="org").rows

    assert (row.get_cell_value("amount"), row.get_cell_value("org_amount")) == (7, 3)


def test_invoice_line_items_table_reads_money_off_line_items():
    line_item = LineItem(
        month=datetime.date(2026, 1, 1),
        payment_unit_id=uuid4(),
        payment_unit_name="Household visit",
        number_approved=2,
        late_delta_units=0,
        flw_pay=Money(Decimal("40"), Decimal("4")),
        org_pay=Money(Decimal("10"), Decimal("1")),
        exchange_rate=Decimal("10"),
    )
    table = InvoiceLineItemsTable("KES", [line_item], show_org=True)

    rows = list(table.as_values())
    row = dict(zip(rows[0], rows[1]))

    assert row["FLW Pay (KES)"] == Decimal("40")
    assert row["Org Pay (KES)"] == Decimal("10")
    assert row["Total Pay (KES)"] == Decimal("50")  # 40 + 10
    assert row["Number Approved"] == 2


@pytest.mark.parametrize("show_org", [False, True])
def test_invoice_deliveries_table_org_column_visibility(show_org):
    table = InvoiceDeliveriesTable("KES", [], show_org=show_org)
    headers = next(table.as_values())
    assert ("FLW Pay (KES)" in headers) is show_org
    assert ("Org Pay (KES)" in headers) is show_org
    assert "Total Pay (KES)" in headers
    assert "Total Pay (USD)" in headers


@pytest.mark.parametrize(("is_delta", "billing_type"), [(False, "First Billing"), (True, "Additional Delivery")])
def test_invoice_deliveries_table_row_values(is_delta, billing_type):
    delivery = WorkPayRow(
        completed_work=CompletedWork(
            entity_name="Baby A",
            date_created=datetime.datetime(2026, 1, 10, tzinfo=datetime.UTC),
            status_modified_date=datetime.datetime(2026, 1, 15, tzinfo=datetime.UTC),
            payment_unit=PaymentUnit(name="Household visit", opportunity=Opportunity(name="Test opp")),
            opportunity_access=OpportunityAccess(user=User(name="flw")),
        ),
        billed_count=1,
        month=datetime.date(2026, 1, 1),
        flw_pay=Money(Decimal("40"), Decimal("4")),
        org_pay=Money(Decimal("10"), Decimal("1")),
        exchange_rate=ExchangeRate(rate=Decimal("10")),
        is_delta=is_delta,
    )
    table = InvoiceDeliveriesTable("KES", [delivery], show_org=True)

    rows = list(table.as_values())
    headers, values = rows[0], rows[1]
    row = dict(zip(headers, values))

    assert row["FLW Pay (KES)"] == 40
    assert row["Org Pay (KES)"] == 10
    assert row["Total Pay (KES)"] == 50  # 40 + 10
    assert row["Total Pay (USD)"] == 5  # 4 + 1
    assert row["Billing Month"] == "January 2026"
    assert row["Billing Type"] == billing_type
    assert "First Visit Date" in headers
    assert "First Approved Date" in headers


def _make_table(opportunity, per_page=25):
    data = get_worker_tasks_base_queryset(opportunity)
    table = WorkerTasksTable(data, org_slug="test-org", opp_id=opportunity.opportunity_id)
    rf = RequestFactory()
    request = rf.get("/")
    RequestConfig(request, paginate={"per_page": per_page}).configure(table)
    return table


@pytest.mark.django_db
def test_worker_tasks_table_groups_by_user(opportunity):
    access1 = OpportunityAccessFactory(opportunity=opportunity, accepted=True, user__name="Alice")
    UserInviteFactory(opportunity=opportunity, opportunity_access=access1, status="accepted")
    access2 = OpportunityAccessFactory(opportunity=opportunity, accepted=True, user__name="Bob")
    UserInviteFactory(opportunity=opportunity, opportunity_access=access2, status="invited")

    task_type = TaskTypeFactory(opportunity=opportunity, app=opportunity.deliver_app, is_active=True)
    AssignedTaskFactory(opportunity_access=access1, task_type=task_type, status=AssignedTaskStatus.ASSIGNED)
    AssignedTaskFactory(opportunity_access=access1, task_type=task_type, status=AssignedTaskStatus.COMPLETED)
    AssignedTaskFactory(opportunity_access=access2, task_type=task_type, status=AssignedTaskStatus.ASSIGNED)

    data = get_worker_tasks_base_queryset(opportunity)
    rows = list(data)
    assert len(rows) == 3

    # Alice's 2 tasks should come first (sorted by name), grouped together
    assert rows[0].pk == rows[1].pk == access1.pk
    assert rows[2].pk == access2.pk


@pytest.mark.django_db
def test_worker_tasks_table_empty(opportunity):
    table = _make_table(opportunity)
    rows = list(table.rows)
    assert len(rows) == 0


@pytest.mark.django_db
@pytest.mark.parametrize("table_class", [OpportunityTable, ProgramManagerOpportunityTable])
@pytest.mark.parametrize(
    "relationship,role,offered",
    [
        ("delivery", Role.ADMIN, True),
        ("delivery", Role.MEMBER, True),
        ("watcher", Role.ADMIN, False),
        ("delivery", Role.VIEWER, False),
    ],
    ids=["manager", "member", "watching_org", "viewer_role"],
)
def test_invoice_action_needs_more_than_view_access(
    table_class, relationship, role, offered, opp_orgs, pm_opportunity, user
):
    """The invoice list itself requires standard access, so a viewer must not be sent there."""
    org = opp_orgs[relationship]
    request = make_request(user, org=org, membership=make_membership(org, user, role))
    table = table_class([pm_opportunity], org_slug=org.slug, request=request)

    actions = table.render_actions(pm_opportunity)

    assert "View Opportunity" in actions
    assert ("View Invoices" in actions) is offered


@pytest.mark.parametrize(
    "amount_usd, expected",
    [
        (Decimal("5931.80"), 'data-amount-usd="5931.80"'),
        # An unpriced invoice must not look like a zero-value one to the selection bar.
        (None, 'data-amount-usd=""'),
        (Decimal("0.00"), 'data-amount-usd="0.00"'),
    ],
)
def test_payment_invoice_table_carries_the_usd_amount_for_selection(opportunity, amount_usd, expected):
    invoice = PaymentInvoiceFactory(opportunity=opportunity, amount_usd=amount_usd)
    table = PaymentInvoiceTable(
        [invoice],
        org_slug=opportunity.organization.slug,
        opportunity=opportunity,
        csrf_token="token",
    )
    assert expected in table.as_html(RequestFactory().get("/"))


def _rendered_context(render):
    """The context `render` drew its template with, captured from Django's test-mode template_rendered signal."""
    contexts = []

    def capture(sender, context, **kwargs):
        contexts.append(context)

    template_rendered.connect(capture)
    try:
        render()
    finally:
        template_rendered.disconnect(capture)
    return contexts[0]


@pytest.mark.parametrize("over_limit", [0, 2], ids=["within_limit", "over_limit"])
def test_worker_delivery_table_counts(over_limit):
    record = WorkerDelivery(
        opportunity_access=None,
        payment_unit_label="Visit",
        payment_unit_ids=[uuid4()],
        allocation=5,
        pending=1,
        approved=1,
        rejected=4,
        over_limit=over_limit,
        incomplete=1,
    )
    table = WorkerDeliveryTable([record], org_slug="org", opp_id="opp")

    progress = _rendered_context(lambda: table.render_delivery_progress(record))
    delivered = _rendered_context(lambda: table.render_delivered(record))

    # Only pending and approved work counts towards the allocation.
    assert (progress["current"], progress["percentage"]) == (2, 40.0)
    # Over-limit work is listed on its own, not inside Completed.
    assert delivered["value"] == 6 + over_limit
    assert [row["value"] for row in delivered["rows"]] == [6, 1, over_limit]
    assert delivered["over_limit"] == bool(over_limit)
    assert table.has_over_limit == bool(over_limit)
    assert table.rows[0].get_cell("payment_unit") == "Visit"


def test_worker_delivery_table_summary_row():
    access = SimpleNamespace(
        opportunity_access_id=uuid4(),
        user=SimpleNamespace(user_id=uuid4(), name="Worker", username="worker"),
        status=None,
        suspended=False,
        last_active=None,
    )
    counts = {"allocation": 5, "pending": 1, "approved": 1, "rejected": 0, "over_limit": 0, "incomplete": 0}
    units = [
        WorkerDelivery(opportunity_access=access, payment_unit_label=name, payment_unit_ids=[uuid4()], **counts)
        for name in ("Visit", "Screening")
    ]
    record = WorkerDelivery(
        opportunity_access=access,
        payment_unit_label="2 payment units",
        payment_unit_ids=[unit.payment_unit_ids[0] for unit in units],
        sub_rows=units,
        **counts,
    )
    table = WorkerDeliveryTable([record], org_slug="org", opp_id="opp")
    summary = table.rows[0]

    payment_unit = summary.get_cell("payment_unit")
    assert strip_tags(payment_unit).strip() == "2 payment units"
    assert '@click="open = !open"' in payment_unit
    summary_counts_url = _rendered_context(lambda: summary.get_cell("pending"))["counts_url"]
    assert _payment_unit_ids(summary_counts_url) == [str(unit_id) for unit_id in record.payment_unit_ids]

    for sub_row, unit in zip(record.bound_sub_rows, units):
        assert all(sub_row.get_cell(name) == "" for name in table.header_columns)
        assert sub_row.get_cell("payment_unit") == unit.payment_unit_label
        counts_url = _rendered_context(lambda: sub_row.get_cell("pending"))["counts_url"]
        assert _payment_unit_ids(counts_url) == [str(unit_id) for unit_id in unit.payment_unit_ids]


def _payment_unit_ids(url):
    return parse_qs(urlparse(url).query)["payment_unit_id"]


def test_pay_rate_history_table_rows_expand_to_edits():
    edited_on = datetime.datetime(2027, 1, 5, tzinfo=datetime.UTC)
    edit = PayRateEditRow(
        edit=PayRateEdit(
            old_flw_amount=4,
            old_org_amount=None,
            new_flw_amount=8,
            new_org_amount=1,
            edited_by="pm@example.com",
            edited_on=edited_on,
        ),
        edited_by="Mary PM",
    )
    record = PayRateRow(
        rate=PaymentUnitRate(flw_amount=8, org_amount=1, effective_from=datetime.date(2027, 1, 1)),
        status=PayRateStatus.ACTIVE,
        set_by=None,
        set_on=None,
        cancelled_by="",
        edits=[edit],
    )
    table = PayRateHistoryTable([record], currency="KES")
    rate_row, [edit_row] = table.rows[0], record.bound_sub_rows

    cells = ("effective_from", "worker_pay", "org_pay", "changed_by", "changed_on")
    assert [str(rate_row.get_cell(name)) for name in cells] == ["01-Jan-2027", "8 (KES)", "1 (KES)", "—", "—"]
    assert [str(edit_row.get_cell(name)) for name in cells] == [
        "",
        "4 → 8 (KES)",
        "— → 1 (KES)",
        "Mary PM",
        "05-Jan-2027 00:00",
    ]
    status = rate_row.get_cell("status")
    assert "1 edit" in status
    assert "to the rate effective 01-Jan-2027" in status
    assert strip_tags(edit_row.get_cell("status")).strip() == ""
