import datetime
from dataclasses import dataclass, field

import django_tables2 as tables
from django.utils.translation import gettext_lazy
from django_tables2.rows import BoundRow

from commcare_connect.opportunity.models import PaymentUnitRate, PayRateStatus
from commcare_connect.opportunity.models.payment_units import PayRateEdit
from commcare_connect.utils.tables import DMYTColumn

# Ended and Initial Rate use the neutral "label" style
_BADGE_CLASSES = {
    PayRateStatus.ACTIVE: "positive-light",
    PayRateStatus.SCHEDULED: "warning-light",
    PayRateStatus.CANCELLED: "negative-light",
}


@dataclass
class PayRateEditRow:
    edit: PayRateEdit
    edited_by: str

    @property
    def effective_from(self):
        return None

    @property
    def worker_pay(self):
        return _change_text(self.edit.old_flw_amount, self.edit.new_flw_amount)

    @property
    def org_pay(self):
        return _change_text(self.edit.old_org_amount, self.edit.new_org_amount)

    @property
    def changed_by(self):
        return self.edited_by

    @property
    def changed_on(self):
        return self.edit.edited_on


@dataclass
class PayRateRow:
    rate: PaymentUnitRate
    status: PayRateStatus
    # None when not known: see _pay_rate_rows
    set_by: str | None
    set_on: datetime.datetime | None
    cancelled_by: str
    edits: list[PayRateEditRow]
    # Set by PayRateHistoryTable
    bound_sub_rows: list = field(default_factory=list)

    @property
    def badge_class(self):
        return _BADGE_CLASSES.get(self.status, "label")

    @property
    def effective_from(self):
        return self.rate.effective_from

    @property
    def worker_pay(self):
        return self.rate.flw_amount

    @property
    def org_pay(self):
        return self.rate.org_amount

    @property
    def changed_by(self):
        return self.set_by

    @property
    def changed_on(self):
        return self.set_on


def _is_edit(record):
    return isinstance(record, PayRateEditRow)


def _change_text(old, new):
    return f"{'—' if old is None else old} → {new}"


class PayRateHistoryTable(tables.Table):
    """A row per pay rate, newest first, expanding to the edits made to its amounts."""

    effective_from = DMYTColumn(
        verbose_name=gettext_lazy("Effective"),
        default="",
        attrs={"td": {"class": lambda record: "" if _is_edit(record) else "font-medium text-brand-deep-purple"}},
    )
    worker_pay = tables.Column(verbose_name=gettext_lazy("Worker Pay"))
    org_pay = tables.Column(verbose_name=gettext_lazy("Org Pay"))
    changed_by = tables.Column(verbose_name=gettext_lazy("Changed By"), default="—")
    changed_on = DMYTColumn(verbose_name=gettext_lazy("Changed On"), default="—")
    status = tables.TemplateColumn(
        verbose_name=gettext_lazy("Status"),
        template_name="opportunity/partials/pay_rate_status_cell.html",
    )

    class Meta:
        orderable = False
        row_attrs = {"class": lambda record: "text-gray-500" if _is_edit(record) else ""}
        empty_text = gettext_lazy("No pay rates yet.")
        template_name = "tables/expandable_rows_table.html"

    def __init__(self, data, *args, currency="", **kwargs):
        self.currency = currency
        super().__init__(data, *args, **kwargs)
        for record in self.data:
            record.bound_sub_rows = [BoundRow(edit, table=self) for edit in record.edits]

    def render_worker_pay(self, value):
        return f"{value} ({self.currency})"

    def render_org_pay(self, value):
        return f"{value} ({self.currency})"
