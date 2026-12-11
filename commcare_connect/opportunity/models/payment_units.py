"""Payment units, their pay rate history, and the deliver units that count towards them."""

from __future__ import annotations

import datetime
import logging
from dataclasses import dataclass
from operator import attrgetter
from uuid import uuid4

import pghistory
from django.core.validators import MinValueValidator
from django.db import models, transaction
from django.db.models import Q
from django.utils.timezone import now
from django.utils.translation import gettext_lazy as _

from commcare_connect.opportunity.models.commcare_app import CommCareApp
from commcare_connect.opportunity.models.opportunity import Opportunity
from commcare_connect.utils.db import BaseModel

logger = logging.getLogger(__name__)

# Recorded as the author of pay rate rows the system writes
SYSTEM_USER = "system"


class PaymentUnit(models.Model):
    payment_unit_id = models.UUIDField(editable=False, default=uuid4, unique=True)
    opportunity = models.ForeignKey(Opportunity, on_delete=models.PROTECT)
    amount = models.PositiveIntegerField()
    org_amount = models.PositiveIntegerField(default=0)
    name = models.CharField(max_length=255)
    # Shown to workers in the mobile app in place of the internal name, when set
    display_name = models.CharField(max_length=30, blank=True, default="")
    description = models.TextField()
    max_total = models.IntegerField(null=True)
    # None means the payment unit has no daily limit
    max_daily = models.IntegerField(null=True, blank=True, validators=[MinValueValidator(1)])
    parent_payment_unit = models.ForeignKey(
        "self",
        on_delete=models.DO_NOTHING,
        related_name="child_payment_units",
        blank=True,
        null=True,
    )
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)

    # Not a field: recorded as the creator of a new unit's Initial Pay Rate. Create paths that know the user set it
    # before saving; factories and seed commands leave it as SYSTEM_USER.
    pay_rate_created_by = SYSTEM_USER

    def __str__(self):
        return self.name

    # Every way of creating or editing a unit (form, automation API, admin, factories, seed commands) saves it here,
    # so the pay rate history follows amount/org_amount: a new unit gets its Initial Pay Rate, and a pay edit updates
    # the Active Pay Rate in place. Temporary: CCCT-3018 moves pay to the pay rate form and does this explicitly.
    def save(self, *args, **kwargs):
        adding = self._state.adding
        with transaction.atomic():
            super().save(*args, **kwargs)
            if adding:
                self.pay_rates.create(
                    flw_amount=self.amount,
                    org_amount=self.org_amount,
                    effective_from=now().date(),
                    created_by=self.pay_rate_created_by,
                    modified_by=self.pay_rate_created_by,
                )
            else:
                self._sync_active_pay_rate()

    def _sync_active_pay_rate(self):
        rate = self.current_pay_rate
        # None only for a unit created during the deploy, until backfill_pay_rates gives it a row
        if rate and (rate.flw_amount, rate.org_amount) != (self.amount, self.org_amount):
            rate.flw_amount, rate.org_amount, rate.modified_by = self.amount, self.org_amount, SYSTEM_USER
            rate.save(update_fields=["flw_amount", "org_amount", "modified_by", "date_modified"])

    def pay_rate_on(self, day: datetime.date) -> PaymentUnitRate | None:
        """The pay rate in effect on `day`: the latest live rate effective on or before it."""
        rates = [rate for rate in self.pay_rates.all() if rate.cancelled_on is None and rate.effective_from <= day]
        return max(rates, key=attrgetter("effective_from"), default=None)

    @property
    def current_pay_rate(self):
        """The Active Pay Rate: what workers are paid today."""
        return self.pay_rate_on(now().date())

    @property
    def initial_pay_rate(self):
        rates = [rate for rate in self.pay_rates.all() if rate.cancelled_on is None]
        return min(rates, key=attrgetter("effective_from"), default=None)

    def pay_rate_history(self) -> list[PaymentUnitRate]:
        return sorted(self.pay_rates.all(), key=attrgetter("effective_from", "pk"), reverse=True)

    @property
    def current_flw_amount(self):
        """Worker pay per delivery today, from the Active Pay Rate."""
        return self.active_pay_rate().flw_amount

    @property
    def current_org_amount(self):
        """Org pay per delivery today, from the Active Pay Rate."""
        return self.active_pay_rate().org_amount

    @property
    def budget_cost_per_delivery(self):
        """What one delivery costs the opportunity's budget: worker pay plus org pay, at the Active Pay Rate."""
        # TODO(CCCT-3018): budget at the highest of the active and scheduled rates, so claims allocated now still fit
        # the budget once a higher rate starts. Units have only an active rate until scheduling exists.
        rate = self.active_pay_rate()
        return rate.flw_amount + rate.org_amount

    def active_pay_rate(self):
        """The Active Pay Rate, or a stand-in from the unit's own fields when it has none.

        Read it once where both worker and org pay are needed, so they come from the same rate.
        """
        if self.pk is None:
            # Not saved yet: save() will give it an Initial Pay Rate from these same fields
            return self._pay_rate_from_fields()
        return self.current_pay_rate or self._missing_pay_rate()

    def _missing_pay_rate(self):
        # Only a unit created during the deploy, until backfill_pay_rates gives it a row
        logger.error("Payment unit %s has no Active Pay Rate; using its own pay fields", self.pk)
        return self._pay_rate_from_fields()

    def _pay_rate_from_fields(self):
        # Never saved: stands in for a pay rate row with the fields, which are kept in step until CCCT-3022
        return PaymentUnitRate(payment_unit=self, flw_amount=self.amount, org_amount=self.org_amount)

    def has_payable_visits(self):
        from commcare_connect.opportunity.models.visits import VisitValidationStatus

        # Trial visits get no completed work, so they are never paid. Over-limit ones can still be approved.
        return self._visits().exclude(status=VisitValidationStatus.trial).exists()

    def _visits(self):
        from commcare_connect.opportunity.models.visits import UserVisit

        # Completed work keeps paid visits with this unit after their deliver unit is removed from it, and
        # the opportunity filter drops visits a deliver unit brought from another opportunity's unit
        return UserVisit.objects.filter(
            Q(deliver_unit__payment_unit=self) | Q(completed_work__payment_unit=self),
            opportunity_id=self.opportunity_id,
        )


class PayRateStatus(models.TextChoices):
    SCHEDULED = "scheduled", _("Scheduled")
    ACTIVE = "active", _("Active")
    ENDED = "ended", _("Ended")
    INITIAL = "initial", _("Initial Rate")
    CANCELLED = "cancelled", _("Cancelled")


@dataclass(frozen=True)
class PayRateEdit:
    # old_flw_amount and old_org_amount are None when the rate has no earlier event
    old_flw_amount: int | None
    old_org_amount: int | None
    new_flw_amount: int
    new_org_amount: int
    edited_by: str
    edited_on: datetime.datetime


@pghistory.track(
    pghistory.InsertEvent(),
    pghistory.UpdateEvent(),
    fields=["flw_amount", "org_amount"],
    model_name="PaymentUnitRateEvent",
    obj_field=pghistory.ObjForeignKey(related_name="amount_events"),
)
class PaymentUnitRate(BaseModel):
    """One pay rate in a payment unit's pay rate history. Rows are never deleted, except with their opportunity."""

    payment_unit = models.ForeignKey(PaymentUnit, on_delete=models.PROTECT, related_name="pay_rates")
    flw_amount = models.PositiveIntegerField()
    org_amount = models.PositiveIntegerField(default=0)
    effective_from = models.DateField()
    # User's email, like created_by and modified_by
    cancelled_by = models.CharField(max_length=255, blank=True)
    cancelled_on = models.DateTimeField(null=True, blank=True)
    # When workers were told about the change; a unit's first rate isn't a change, so it stays empty
    workers_notified_on = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["payment_unit", "effective_from"],
                condition=Q(cancelled_on__isnull=True),
                name="unique_live_pay_rate_per_date",
            ),
        ]

    @property
    def status(self) -> PayRateStatus:
        if self.cancelled_on:
            return PayRateStatus.CANCELLED
        if self.effective_from > now().date():
            return PayRateStatus.SCHEDULED
        if self == self.payment_unit.current_pay_rate:
            return PayRateStatus.ACTIVE
        # The unit's first rate, once a later one has replaced it
        if self == self.payment_unit.initial_pay_rate:
            return PayRateStatus.INITIAL
        return PayRateStatus.ENDED

    def amount_edits(self) -> list[PayRateEdit]:
        """Changes to its amounts, oldest first."""
        events = sorted(self.amount_events.all(), key=attrgetter("pgh_id"))
        return [
            PayRateEdit(
                old_flw_amount=before.flw_amount if before else None,
                old_org_amount=before.org_amount if before else None,
                new_flw_amount=event.flw_amount,
                new_org_amount=event.org_amount,
                edited_by=event.pgh_context.metadata.get("user_email", "") if event.pgh_context else "",
                edited_on=event.pgh_created_at,
            )
            # Pair each event with the one before it; None stands in before the first event
            for before, event in zip([None, *events], events)
            if event.pgh_label == "update"
        ]


class DeliverUnitQuerySet(models.QuerySet):
    def for_opportunity(self, opportunity):
        """The units of the opportunity's current deliver app that belong to the opportunity."""
        return self.filter(opportunity=opportunity, app_id=opportunity.deliver_app_id)

    def for_opportunity_including(self, opportunity, unit_ids):
        """``for_opportunity`` plus the given units of the opportunity, which an existing rule may still use.

        A rule set up before the opportunity changed its deliver app points at a unit of the old app.
        Editing the rule must neither reject nor drop it.
        """
        return self.filter(opportunity=opportunity).filter(
            Q(app_id=opportunity.deliver_app_id) | Q(pk__in=[pk for pk in unit_ids if pk])
        )

    def assignable(self, opportunity, payment_unit=None):
        """The opportunity's own units that none of its other payment units count."""
        available = Q(payment_unit__isnull=True)
        if payment_unit:
            available |= Q(payment_unit=payment_unit)
        return self.for_opportunity(opportunity).filter(available)

    def get_or_create_for_opportunity(self, opportunity, slug, defaults=None):
        """Find or create the opportunity's unit for ``slug``, never one belonging to another opportunity.

        When an app is reused by a new opportunity, it gets fresh units, so configuring its payment
        units can't take the previous opportunity's units away from it.
        """
        return self.get_or_create(
            opportunity=opportunity, app_id=opportunity.deliver_app_id, slug=slug, defaults=defaults
        )


class DeliverUnit(models.Model):
    opportunity = models.ForeignKey(
        Opportunity,
        on_delete=models.CASCADE,
        related_name="deliver_units",
    )
    app = models.ForeignKey(
        CommCareApp,
        on_delete=models.CASCADE,
        related_name="deliver_units",
    )
    slug = models.SlugField(max_length=100)
    name = models.CharField(max_length=255)
    # Shown to workers in the mobile app in place of the internal name, when set
    display_name = models.CharField(max_length=30, blank=True, default="")
    payment_unit = models.ForeignKey(
        PaymentUnit,
        on_delete=models.DO_NOTHING,
        related_name="deliver_units",
        related_query_name="deliver_unit",
        null=True,
    )
    optional = models.BooleanField(default=False)

    objects = DeliverUnitQuerySet.as_manager()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["opportunity", "app", "slug"], name="unique_deliver_unit_per_opportunity"),
        ]

    def __str__(self):
        return self.name
