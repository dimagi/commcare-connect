from collections import namedtuple
from dataclasses import dataclass, field
from datetime import timedelta
from uuid import UUID

from django.contrib.humanize.templatetags.humanize import intcomma
from django.db.models import (
    Case,
    CharField,
    Count,
    DateTimeField,
    DecimalField,
    DurationField,
    Exists,
    ExpressionWrapper,
    F,
    FloatField,
    IntegerField,
    Max,
    Min,
    OuterRef,
    Q,
    Subquery,
    Sum,
    UUIDField,
    Value,
    When,
)
from django.db.models.functions import Coalesce, NullIf, Round
from django.utils.timezone import now
from django.utils.translation import ngettext

from commcare_connect.microplanning.models import WorkArea
from commcare_connect.opportunity.models import (
    Assessment,
    AssignedTask,
    AssignedTaskStatus,
    CompletedModule,
    CompletedWork,
    CompletedWorkStatus,
    Opportunity,
    OpportunityAccess,
    OpportunityClaim,
    OpportunityClaimLimit,
    OpportunityStatus,
    Payment,
    UserInvite,
    UserInviteStatus,
    UserVisit,
    VisitReviewStatus,
    VisitValidationStatus,
)
from commcare_connect.organization.models import UserOrganizationMembership
from commcare_connect.program.utils import opportunities_accessible_to_org, programs_administered_by
from commcare_connect.utils.permission_const import ALL_ORG_ACCESS


def inactive_workers_subquery(days_ago):
    subquery = (
        OpportunityAccess.objects.filter(
            opportunity_id=OuterRef("pk"),
            last_active__isnull=False,
            last_active__lt=days_ago,
        )
        .values("opportunity_id")
        .annotate(count=Count("id", distinct=True))
        .values("count")
    )

    return Coalesce(Subquery(subquery, output_field=IntegerField()), Value(0))


def get_deliveries_count_subquery(sum_field=None):
    agg = Sum(sum_field) if sum_field else Count("id", distinct=True)
    return Coalesce(
        Subquery(
            CompletedWork.objects.filter(opportunity_access__opportunity_id=OuterRef("pk"))
            .values("opportunity_access__opportunity_id")
            .annotate(count=agg)
            .values("count")[:1],
            output_field=IntegerField(),
        ),
        0,
    )


def amount_with_currency(amount, currency_code):
    return f"{currency_code + ' ' if currency_code else ''}{intcomma(int(amount or 0))}"


def total_accrued_sq():
    return Coalesce(
        Subquery(
            OpportunityAccess.objects.filter(opportunity_id=OuterRef("pk"))
            .values("opportunity_id")
            .annotate(total=Sum("payment_accrued"))
            .values("total"),
            output_field=IntegerField(),
        ),
        0,
    )


def total_org_accrued_sq():
    return Coalesce(
        Subquery(
            CompletedWork.objects.filter(
                opportunity_access__opportunity_id=OuterRef("pk"), status=CompletedWorkStatus.approved
            )
            .values("opportunity_access__opportunity_id")
            .annotate(total=Sum("saved_org_payment_accrued"))
            .values("total"),
            output_field=IntegerField(),
        ),
        0,
    )


def total_paid_sq():
    return Coalesce(
        Subquery(
            Payment.objects.filter(opportunity_access__opportunity_id=OuterRef("pk"))
            .values("opportunity_access__opportunity_id")
            .annotate(total=Sum("amount"))
            .values("total"),
            output_field=DecimalField(),
        ),
        Value(0, output_field=DecimalField()),
    )


def deliveries_from_yesterday_sq():
    return Coalesce(
        Subquery(
            UserVisit.objects.filter(opportunity_id=OuterRef("pk"), visit_date__gte=now().date() - timedelta(days=1))
            .values("opportunity_id")
            .annotate(count=Count("id", distinct=True))
            .values("count"),
            output_field=IntegerField(),
        ),
        0,
    )


def workers_invited_subquery():
    return Coalesce(
        Subquery(
            UserInvite.objects.filter(opportunity_id=OuterRef("pk"))
            .exclude(status=UserInviteStatus.not_found)
            .values("opportunity_id")
            .annotate(count=Count("id", distinct=True))
            .values("count"),
            output_field=IntegerField(),
        ),
        0,
    )


def pending_invites_subquery():
    return Coalesce(
        Subquery(
            UserInvite.objects.filter(opportunity_id=OuterRef("pk"))
            .exclude(status__in=[UserInviteStatus.not_found, UserInviteStatus.accepted])
            .values("opportunity_id")
            .annotate(count=Count("id", distinct=True))
            .values("count"),
            output_field=IntegerField(),
        ),
        0,
    )


def started_learning_subquery():
    return Coalesce(
        Subquery(
            OpportunityAccess.objects.filter(opportunity_id=OuterRef("pk"), date_learn_started__isnull=False)
            .values("opportunity_id")
            .annotate(count=Count("id", distinct=True))
            .values("count"),
            output_field=IntegerField(),
        ),
        Value(0),
    )


def get_annotated_opportunity_access(opportunity: Opportunity):
    learn_modules_count = _learn_modules_count(opportunity)
    access_objects = (
        UserInvite.objects.filter(opportunity=opportunity)
        .select_related("opportunity_access", "opportunity_access__opportunityclaim", "opportunity_access__user")
        .annotate(
            last_visit_date_d=Max(
                "opportunity_access__uservisit__visit_date",
                filter=~Q(opportunity_access__uservisit__status=VisitValidationStatus.trial),
            ),
            date_deliver_started=Min(
                "opportunity_access__uservisit__visit_date",
            ),
            passed_assessment=Count(
                "opportunity_access__assessment",
                filter=Q(opportunity_access__assessment__passed=True),
                distinct=True,
            ),
            completed_modules_count=Count(
                "opportunity_access__completedmodule__module",
                distinct=True,
            ),
            job_claimed=Case(
                When(
                    Q(opportunity_access__opportunityclaim__isnull=False),
                    then="opportunity_access__opportunityclaim__date_claimed",
                )
            ),
        )
        .annotate(
            date_learn_completed=Case(
                When(
                    Q(completed_modules_count=learn_modules_count),
                    then=Max(
                        "opportunity_access__completedmodule__date",
                    ),
                )
            )
        )
        .order_by("opportunity_access__user__name")
    )

    return access_objects


def get_annotated_opportunity_access_deliver_status(opportunity: Opportunity, filters: dict):
    filters = filters or {}
    access_objects = []
    for payment_unit in opportunity.paymentunit_set.order_by("pk"):
        queryset = OpportunityAccess.objects.filter(opportunity=opportunity, accepted=True)
        if last_active_days := filters.get("last_active"):
            last_active_date = now() - timedelta(days=int(last_active_days))
            queryset = queryset.filter(last_active__lt=last_active_date)

        total_visits_sq = Subquery(
            OpportunityClaimLimit.objects.filter(
                opportunity_claim__opportunity_access_id=OuterRef("pk"), payment_unit=payment_unit
            ).values("max_visits")[:1],
            output_field=IntegerField(),
        )

        last_visit_sq = Subquery(
            UserVisit.objects.filter(opportunity_access_id=OuterRef("pk"))
            .values("opportunity_access_id")
            .annotate(max_visit_date=Max("visit_date"))
            .values("max_visit_date")[:1],
            output_field=DateTimeField(null=True),
        )

        last_module_sq = Subquery(
            CompletedModule.objects.filter(opportunity_access_id=OuterRef("pk"))
            .values("opportunity_access_id")
            .annotate(max_module_date=Max("date"))
            .values("max_module_date")[:1],
            output_field=DateTimeField(null=True),
        )

        duplicate_sq = Subquery(
            CompletedWork.objects.filter(
                opportunity_access_id=OuterRef("pk"),
                payment_unit=payment_unit,
                saved_completed_count__gt=1,
            )
            .values("opportunity_access_id")
            .annotate(duplicate_count=Count("id", distinct=True))
            .values("duplicate_count")[:1],
            output_field=IntegerField(),
        )

        def completed_work_status_subquery(status_value, sum_field=None):
            agg = Sum(sum_field) if sum_field else Count("id", distinct=True)
            return Subquery(
                CompletedWork.objects.filter(
                    opportunity_access_id=OuterRef("pk"), payment_unit=payment_unit, status=status_value
                )
                .values("opportunity_access_id")
                .annotate(status_count=agg)
                .values("status_count")[:1],
                output_field=IntegerField(),
            )

        pending_count_sq = completed_work_status_subquery(CompletedWorkStatus.pending)
        approved_count_sq = completed_work_status_subquery(
            CompletedWorkStatus.approved, sum_field="saved_approved_count"
        )
        rejected_count_sq = completed_work_status_subquery(CompletedWorkStatus.rejected)
        over_limit_count_sq = completed_work_status_subquery(CompletedWorkStatus.over_limit)
        incomplete_count_sq = completed_work_status_subquery(CompletedWorkStatus.incomplete)

        queryset = queryset.annotate(
            status=Subquery(UserInvite.objects.filter(opportunity_access=OuterRef("pk")).values("status")[:1]),
            payment_unit_id=Value(payment_unit.pk, output_field=IntegerField()),
            payment_unit_payment_unit_id=Value(payment_unit.payment_unit_id, output_field=UUIDField()),
            payment_unit=Value(payment_unit.name, output_field=CharField()),
            total_visits=Coalesce(total_visits_sq, Value(None, output_field=IntegerField())),  # Optional
            _last_visit_val=Coalesce(last_visit_sq, Value(None, output_field=DateTimeField())),
            _last_module_val=Coalesce(last_module_sq, Value(None, output_field=DateTimeField())),
            pending=Coalesce(pending_count_sq, Value(0)),
            approved=Coalesce(approved_count_sq, Value(0)),
            rejected=Coalesce(rejected_count_sq, Value(0)),
            duplicate=Coalesce(duplicate_sq, Value(0)),
            over_limit=Coalesce(over_limit_count_sq, Value(0)),
            incomplete=Coalesce(incomplete_count_sq, Value(0)),
        )

        queryset = (
            queryset.annotate(delivered=(F("pending") + F("approved") + F("rejected") + F("over_limit")))
            .select_related("user")
            .order_by("user__name")
        )

        if filters.get("has_duplicates", None) is not None:
            has_duplicates = filters["has_duplicates"]
            if has_duplicates:
                queryset = queryset.filter(duplicate__gt=0)
            else:
                queryset = queryset.filter(duplicate=0)
        if filters.get("has_overlimit", None) is not None:
            has_overlimit = filters["has_overlimit"]
            if has_overlimit:
                queryset = queryset.filter(over_limit__gt=0)
            else:
                queryset = queryset.filter(over_limit=0)
        if filters.get("review_pending", None) is not None:
            review_pending = filters["review_pending"]
            if review_pending:
                queryset = queryset.filter(pending__gt=0)
            else:
                queryset = queryset.filter(pending=0)

        if filters.get("has_flags", None) not in (None, ""):
            flagged_visits_sq = UserVisit.objects.filter(
                deliver_unit__payment_unit=payment_unit, opportunity_access_id=OuterRef("pk"), flagged=True
            )
            queryset = queryset.annotate(has_flags=Exists(flagged_visits_sq)).filter(has_flags=filters["has_flags"])

        access_objects += queryset
    access_objects.sort(key=lambda a: a.user.name)
    return access_objects


COUNT_FIELDS = ("pending", "approved", "rejected", "over_limit", "incomplete")


@dataclass
class WorkerDelivery:
    """A row on the Deliver tab: one payment unit, or a worker's summary row totalling `sub_rows`."""

    opportunity_access: OpportunityAccess
    payment_unit_label: str
    payment_unit_ids: list[UUID]
    allocation: int | None
    pending: int
    approved: int
    rejected: int
    over_limit: int
    incomplete: int
    sub_rows: list["WorkerDelivery"] = field(default_factory=list)

    @property
    def status(self):
        return self.opportunity_access.status

    @property
    def delivered(self):
        return self.pending + self.approved + self.rejected + self.over_limit

    @property
    def progress(self):
        return self.pending + self.approved

    @property
    def has_allocation_or_work(self):
        return self.allocation is not None or self.delivered > 0 or self.incomplete > 0


def get_worker_deliveries(opportunity: Opportunity, filters: dict):
    """One `WorkerDelivery` per worker, built from the per-payment-unit rows of
    `get_annotated_opportunity_access_deliver_status`.

    That query returns a row for every payment unit in the opportunity, so units the worker has
    neither an allocation for nor any work in are dropped. A worker with nothing anywhere keeps
    them all, since they could deliver in any of them. Sub-rows and `payment_unit_ids` follow the
    payment units' creation order.
    """
    rows_by_access = {}
    for row in get_annotated_opportunity_access_deliver_status(opportunity, filters):
        rows_by_access.setdefault(row.pk, []).append(row)

    deliveries = []
    for rows in rows_by_access.values():
        units = [_unit_row(row) for row in rows]
        deliveries.append(_worker_row([unit for unit in units if unit.has_allocation_or_work] or units))
    return deliveries


def _unit_row(row):
    return WorkerDelivery(
        opportunity_access=row,
        payment_unit_label=row.payment_unit,
        payment_unit_ids=[row.payment_unit_payment_unit_id],
        allocation=row.total_visits,
        **{name: getattr(row, name) for name in COUNT_FIELDS},
    )


def _worker_row(units):
    if len(units) == 1:
        return units[0]
    count = len(units)
    allocations = [unit.allocation for unit in units if unit.allocation is not None]
    return WorkerDelivery(
        opportunity_access=units[0].opportunity_access,
        payment_unit_label=ngettext("%(count)d payment unit", "%(count)d payment units", count) % {"count": count},
        payment_unit_ids=[unit_id for unit in units for unit_id in unit.payment_unit_ids],
        allocation=sum(allocations) if allocations else None,
        sub_rows=units,
        **{name: sum(getattr(unit, name) for unit in units) for name in COUNT_FIELDS},
    )


def get_payment_report_data(opportunity: Opportunity, usd=False):
    PaymentReportData = namedtuple(
        "PaymentReportData", ["payment_unit", "approved", "user_payment_accrued", "nm_payment_accrued"]
    )

    accrued_attr = "saved_payment_accrued_usd" if usd else "saved_payment_accrued"
    org_accrued_attr = "saved_org_payment_accrued_usd" if usd else "saved_org_payment_accrued"
    report_data_qs = (
        CompletedWork.objects.filter(
            opportunity_access__opportunity=opportunity,
            status=CompletedWorkStatus.approved,
        )
        .values("payment_unit__name")
        .annotate(
            approved=Count("id"),
            user_payment_accrued=Sum(accrued_attr),
            nm_payment_accrued=Sum(org_accrued_attr),
        )
        .order_by("payment_unit__name")
    )

    data = []
    total_user_payment_accrued = 0
    total_nm_payment_accrued = 0

    for group in report_data_qs:
        user_payment = group["user_payment_accrued"] or 0
        nm_payment = group["nm_payment_accrued"] or 0

        total_user_payment_accrued += user_payment
        total_nm_payment_accrued += nm_payment

        data.append(
            PaymentReportData(
                group["payment_unit__name"],
                group["approved"],
                user_payment,
                nm_payment,
            )
        )

    return data, total_user_payment_accrued, total_nm_payment_accrued


class TieredQueryset:
    # This queryset enables targetted count, order_by, pagination
    #   for large querysets on which it may not be efficient to run
    #   them.
    #
    # This works by passing a base_queryset that just returns ids
    #   and data_qs_fn which returns the data for those ids
    def __init__(self, base_qs, data_qs_fn):
        self.base_qs = base_qs
        self.data_qs_fn = data_qs_fn
        self._ordered_qs = base_qs  # default unless order_by is called

    def count(self):
        return self.base_qs.count()

    def __getitem__(self, key):
        if isinstance(key, slice):
            page_qs = self._ordered_qs[key]
            ids = list(page_qs.values_list("id", flat=True))
            return list(self.data_qs_fn(ids))
        else:
            obj = self._ordered_qs[key]
            result = list(self.data_qs_fn([obj.id]))
            return result[0]

    def __iter__(self):
        return iter(self[:])

    def order_by(self, *fields):
        self._ordered_qs = self.base_qs.order_by(*fields)
        return self


class OpportunityData:
    def __init__(self, org, can_act_as_program_manager, filters, search_term=None):
        self.org = org
        self.can_act_as_program_manager = can_act_as_program_manager
        self.filters = filters
        self.search_term = search_term

    def get_data(self):
        base_qs = self.get_base_qs(self.org, self.filters, self.search_term)

        def data_qs(ids):
            return self.get_data_qs(self.org, ids, self.can_act_as_program_manager)

        return TieredQueryset(base_qs, data_qs)

    @staticmethod
    def get_base_qs(organization, filters, search_term=None):
        today = now().date()
        base_filter = Q(archived=False)
        is_test = filters.get("is_test", None)
        if is_test not in ["", None]:
            base_filter &= Q(is_test=is_test)
        programs = filters.get("program", [])
        if programs:
            base_filter &= Q(program__slug__in=programs)
        delivery_types = filters.get("delivery_type", [])
        if delivery_types:
            base_filter &= Q(delivery_type_id__in=delivery_types)
        base_filter &= _date_range_filter("start_date", filters.get("start_date"))
        base_filter &= _date_range_filter("end_date", filters.get("end_date"))
        if search_term:
            base_filter &= Q(name__icontains=search_term)
        queryset = (
            opportunities_accessible_to_org(organization)
            .filter(base_filter)
            .annotate(
                program_name=F("program__name"),
                delivery_type_name=F("delivery_type__name"),
                status=_opportunity_status(today),
            )
        )
        status = filters.get("status", [])
        if status:
            queryset = queryset.filter(status__in=status)
        return queryset

    @staticmethod
    def get_data_qs(organization, opp_ids, can_act_as_program_manager=False):
        # Meant to be used with a small page of opp_ids (10/20)
        today = now().date()
        three_days_ago = now() - timedelta(days=3)

        pending_approvals_sq = Subquery(
            CompletedWork.objects.filter(
                opportunity_access__opportunity_id=OuterRef("pk"),
            )
            .filter(
                Q(uservisit__status=VisitValidationStatus.pending)  # NM reviews
                | Q(
                    uservisit__review_status=VisitReviewStatus.pending, uservisit__review_created_on__isnull=False
                ),  # PM reviews
            )
            .values("opportunity_access__opportunity_id")
            .annotate(count=Count("id", distinct=True))
            .values("count")[:1],
            output_field=IntegerField(),
        )

        queryset = (
            opportunities_accessible_to_org(organization)
            .filter(id__in=opp_ids)
            .select_related("program")
            .prefetch_related("program__watchers")
            .annotate(
                program_name=F("program__name"),
                delivery_type_name=F("delivery_type__name"),
                pending_invites=pending_invites_subquery(),
                pending_approvals=Coalesce(pending_approvals_sq, Value(0)),
                total_accrued=total_accrued_sq(),
                total_paid=total_paid_sq(),
                payments_due=ExpressionWrapper(
                    F("total_accrued") - F("total_paid"),
                    output_field=DecimalField(),
                ),
                inactive_workers=inactive_workers_subquery(three_days_ago),
                status=_opportunity_status(today),
            )
        )

        # Show additional details for any org that can act as program manager
        if can_act_as_program_manager:
            deliveries_agg = (
                CompletedWork.objects.filter(opportunity_access__opportunity_id__in=opp_ids)
                .values("opportunity_access__opportunity_id")
                .annotate(
                    total_deliveries=Coalesce(Sum("saved_completed_count"), Value(0)),
                    verified_deliveries=Coalesce(
                        Sum("saved_approved_count", filter=Q(status=CompletedWorkStatus.approved)), Value(0)
                    ),
                )
            )
            deliveries_by_opp = {
                item["opportunity_access__opportunity_id"]: {
                    "total_deliveries": item["total_deliveries"],
                    "verified_deliveries": item["verified_deliveries"],
                }
                for item in deliveries_agg
            }

            workers_agg = (
                OpportunityAccess.objects.filter(opportunity_id__in=opp_ids)
                .values("opportunity_id")
                .annotate(
                    total_workers=Count("id", distinct=True),
                    started_learning=Count("id", filter=Q(date_learn_started__isnull=False), distinct=True),
                )
            )
            workers_by_opp = {
                item["opportunity_id"]: {
                    "total_workers": item["total_workers"],
                    "started_learning": item["started_learning"],
                }
                for item in workers_agg
            }

            for opp in queryset:
                delivery_stats = deliveries_by_opp.get(opp.id, {})
                worker_stats = workers_by_opp.get(opp.id, {})
                opp.total_deliveries = delivery_stats.get("total_deliveries", 0)
                opp.verified_deliveries = delivery_stats.get("verified_deliveries", 0)
                opp.total_workers = worker_stats.get("total_workers", 0)
                opp.started_learning = worker_stats.get("started_learning", 0)
                opp.active_workers = opp.started_learning - opp.inactive_workers

        # preserve the order of opp_ids argument
        qs_by_id = {opp.id: opp for opp in queryset}
        return [qs_by_id[oid] for oid in opp_ids if oid in qs_by_id]


def _opportunity_status(today):
    return Case(
        When(Q(active=True) & Q(end_date__gte=today), then=Value(OpportunityStatus.ACTIVE)),
        When(Q(active=True) & Q(end_date__lt=today), then=Value(OpportunityStatus.ENDED)),
        default=Value(OpportunityStatus.INACTIVE),
        output_field=IntegerField(),
    )


def _date_range_filter(field, date_range):
    q = Q()
    if not date_range:
        return q
    if date_range.start:
        q &= Q(**{f"{field}__gte": date_range.start})
    if date_range.stop:
        q &= Q(**{f"{field}__lte": date_range.stop})
    return q


def get_worker_table_data(opportunity, search_term=None):
    qs = UserInvite.objects.filter(opportunity=opportunity)
    if search_term:
        qs = qs.filter(
            Q(opportunity_access__user__name__icontains=search_term) | Q(phone_number__icontains=search_term)
        )
    return qs.annotate(
        days_to_complete_learn=ExpressionWrapper(
            F("opportunity_access__completed_learn_date") - F("opportunity_access__date_learn_started"),
            output_field=DurationField(),
        ),
        first_delivery=Min(
            "opportunity_access__uservisit__visit_date",
        ),
        days_to_start_delivery=Case(
            When(
                opportunity_access__date_learn_started__isnull=False,
                first_delivery__isnull=False,
                then=ExpressionWrapper(
                    F("first_delivery") - F("opportunity_access__date_learn_started"), output_field=DurationField()
                ),
            ),
            default=None,
            output_field=DurationField(),
        ),
    ).select_related("opportunity_access", "opportunity_access__user")


def get_worker_learn_table_data(opportunity):
    learn_modules_count = _learn_modules_count(opportunity)

    def assessment_exists_subquery(passed: bool):
        return Assessment.objects.filter(opportunity_access_id=OuterRef("pk"), passed=passed)

    duration_subquery = (
        CompletedModule.objects.filter(opportunity_access=OuterRef("pk"))
        .values("opportunity_access")
        .annotate(total_duration=Sum("duration"))
        .values("total_duration")[:1]
    )
    queryset = OpportunityAccess.objects.filter(opportunity=opportunity, accepted=True).annotate(
        status=Subquery(UserInvite.objects.filter(opportunity_access=OuterRef("pk")).values("status")[:1]),
        completed_modules_count=Count("completedmodule__module", distinct=True),
        assesment_count=Count("assessment", distinct=True),
        learning_hours=Subquery(duration_subquery, output_field=DurationField()),
        modules_completed_percentage=Round(
            ExpressionWrapper(
                F("completed_modules_count") * 100.0 / NullIf(Value(learn_modules_count), Value(0)),
                output_field=FloatField(),
            ),
            1,
        ),
        assessment_status_rank=Case(
            When(Exists(assessment_exists_subquery(passed=True)), then=Value(2)),  # Passed
            When(Exists(assessment_exists_subquery(passed=False)), then=Value(1)),  # Failed
            default=Value(0),
            output_field=IntegerField(),
        ),
    )
    return queryset


def _learn_modules_count(opportunity):
    """Learn-less opportunities have no Learn app, so no modules."""
    return opportunity.learn_app.learn_modules.count() if opportunity.learn_app else 0


def get_worker_tasks_base_queryset(opportunity):
    """Return the annotated queryset for the worker tasks table.

    One row per (worker, active task) pair. Only workers with active tasks
    are included. Ordered by user name then task creation date.
    """
    return (
        OpportunityAccess.objects.filter(opportunity=opportunity, accepted=True)
        .select_related("user")
        .annotate(
            status=Subquery(UserInvite.objects.filter(opportunity_access=OuterRef("pk")).values("status")[:1]),
            task_name=F("assignedtask__task_type__name"),
            task_id=F("assignedtask__task_type__id"),
            date_assigned=F("assignedtask__date_created"),
            task_due_date=F("assignedtask__due_date"),
            task_status=F("assignedtask__status"),
            task_is_active=F("assignedtask__task_type__is_active"),
        )
        .filter(task_is_active=True)
        .order_by("user__name", "assignedtask__date_created")
    )


def get_worker_work_area_table_data(opportunity):
    workarea_qs = WorkArea.objects.filter(opportunity_access=OuterRef("pk")).values("opportunity_access")

    visits_done_subquery = (
        UserVisit.objects.filter(
            opportunity_access=OuterRef("pk"),
            work_area__isnull=False,
        )
        .values("opportunity_access")
        .annotate(total=Count("id"))
        .values("total")[:1]
    )

    return (
        OpportunityAccess.objects.filter(opportunity=opportunity, accepted=True)
        .select_related("user")
        .annotate(
            assigned_buildings=Coalesce(
                Subquery(workarea_qs.annotate(total=Sum("building_count")).values("total")[:1]), Value(0)
            ),
            assigned_visits=Coalesce(
                Subquery(workarea_qs.annotate(total=Sum("expected_visit_count")).values("total")[:1]), Value(0)
            ),
            assigned_work_areas=Coalesce(
                Subquery(workarea_qs.annotate(total=Count("id")).values("total")[:1]), Value(0)
            ),
            assigned_work_area_groups=Coalesce(
                Subquery(workarea_qs.annotate(total=Count("work_area_group", distinct=True)).values("total")[:1]),
                Value(0),
            ),
            visits_done=Coalesce(Subquery(visits_done_subquery), Value(0), output_field=IntegerField()),
        )
    )


def get_opportunity_delivery_progress(opp_id):
    today = now().replace(hour=0, minute=0, second=0, microsecond=0)
    three_days_ago = today - timedelta(days=3)
    yesterday = today - timedelta(days=1)

    accrued_since_yesterday_sq = Coalesce(
        Subquery(
            CompletedWork.objects.filter(
                opportunity_access__opportunity_id=OuterRef("pk"),
                status_modified_date__gte=yesterday,
                status=CompletedWorkStatus.approved,
            )
            .values("opportunity_access__opportunity_id")
            .annotate(total=Sum("saved_payment_accrued"))
            .values("total"),
            output_field=IntegerField(),
        ),
        0,
    )

    most_recent_delivery_sq = Subquery(
        UserVisit.objects.filter(opportunity_id=OuterRef("pk"))
        .values("opportunity_id")
        .annotate(latest=Max("visit_date"))
        .values("latest")[:1],
        output_field=DateTimeField(),
    )

    recent_payment_sq = Subquery(
        Payment.objects.filter(opportunity_access__opportunity_id=OuterRef("pk"))
        .values("opportunity_access__opportunity_id")
        .annotate(latest=Max("date_paid"))
        .values("latest")[:1],
        output_field=DateTimeField(),
    )
    active_tasks_count = Coalesce(
        Subquery(
            AssignedTask.objects.filter(
                opportunity_access__opportunity_id=OuterRef("pk"),
                status=AssignedTaskStatus.ASSIGNED,
            )
            .values("opportunity_access__opportunity_id")
            .annotate(total=Count("pk"))
            .values("total"),
            output_field=IntegerField(),
        ),
        0,
    )

    annotated_opportunity = Opportunity.objects.filter(id=opp_id).annotate(
        inactive_workers=inactive_workers_subquery(three_days_ago),
        deliveries_from_yesterday=deliveries_from_yesterday_sq(),
        accrued_since_yesterday=accrued_since_yesterday_sq,
        most_recent_delivery=most_recent_delivery_sq,
        total_deliveries=get_deliveries_count_subquery(sum_field="saved_completed_count"),
        recent_payment=recent_payment_sq,
        workers_invited=workers_invited_subquery(),
        pending_invites=pending_invites_subquery(),
        total_accrued=total_accrued_sq(),
        total_paid=total_paid_sq(),
        payments_due=ExpressionWrapper(F("total_accrued") - F("total_paid"), output_field=DecimalField()),
        active_tasks_count=active_tasks_count,
    )

    return annotated_opportunity.first()


def get_opportunity_funnel_progress(opp_id):
    claimed_job_subquery = Coalesce(
        Subquery(
            OpportunityClaim.objects.filter(opportunity_access__opportunity_id=OuterRef("pk"))
            .values("opportunity_access__opportunity_id")
            .annotate(count=Count("id", distinct=True))
            .values("count"),
            output_field=IntegerField(),
        ),
        Value(0),
    )

    started_deliveries_subquery = Coalesce(
        Subquery(
            UserVisit.objects.filter(opportunity_id=OuterRef("pk"))
            .values("opportunity_id")
            .annotate(count=Count("user_id", distinct=True))
            .values("count"),
            output_field=IntegerField(),
        ),
        Value(0),
    )

    completed_assessments_subquery = Coalesce(
        Subquery(
            Assessment.objects.filter(opportunity_id=OuterRef("pk"), passed=True)
            .values("opportunity_id")
            .annotate(count=Count("user_id", distinct=True))
            .values("count"),
            output_field=IntegerField(),
        ),
        Value(0),
    )

    completed_learning_subquery = Coalesce(
        Subquery(
            OpportunityAccess.objects.filter(opportunity_id=OuterRef("pk"), completed_learn_date__isnull=False)
            .values("opportunity_id")
            .annotate(count=Count("user_id", distinct=True))
            .values("count"),
            output_field=IntegerField(),
        ),
        Value(0),
    )

    return (
        Opportunity.objects.filter(id=opp_id)
        .annotate(
            workers_invited=workers_invited_subquery(),
            pending_invites=pending_invites_subquery(),
            started_learning_count=started_learning_subquery(),
            claimed_job=claimed_job_subquery,
            started_deliveries=started_deliveries_subquery,
            completed_assessments=completed_assessments_subquery,
            completed_learning=completed_learning_subquery,
        )
        .first()
    )


def api_key_owner_has_left(opportunity: Opportunity) -> bool:
    """True when the opportunity's API key belongs to someone who could no longer replace it.

    The key's owner can replace it while they belong to an organization that may (see
    `_opportunities_with_key_managed_by`), or hold ALL_ORG_ACCESS.
    """
    api_key = opportunity.api_key
    if api_key is None:
        return False
    owner = api_key.user
    owner_org_ids = UserOrganizationMembership.objects.filter(user=owner).values("organization_id")
    if _opportunities_with_key_managed_by(owner_org_ids).filter(pk=opportunity.pk).exists():
        return False
    # Checked last: the owner isn't the request user, so their permission cache is cold and this costs queries.
    return not owner.has_perm(ALL_ORG_ACCESS)


def opportunities_orphaned_by_removal(membership: UserOrganizationMembership) -> list[Opportunity]:
    """The opportunities whose API key would belong to someone who has left once `membership` is removed.

    The rule is `api_key_owner_has_left`'s: the key's owner must stay in an organization that may replace the
    key, or hold ALL_ORG_ACCESS. Archived opportunities are left out, since no one maintains their key.
    """
    user, organization = membership.user, membership.organization
    remaining_org_ids = (
        UserOrganizationMembership.objects.filter(user=user)
        .exclude(organization=organization)
        .values("organization_id")
    )
    opportunities = list(
        _opportunities_with_key_managed_by([organization.id])
        .filter(api_key__user=user, archived=False)
        .exclude(pk__in=_opportunities_with_key_managed_by(remaining_org_ids))
        .order_by("name")
    )
    # Checked last, as in api_key_owner_has_left: the user's permission cache is cold and this costs queries.
    if opportunities and user.has_perm(ALL_ORG_ACCESS):
        return []
    return opportunities


def _opportunities_with_key_managed_by(org_ids):
    """The opportunities whose API key these orgs may replace: those in programs they own or fund.

    These are the program admins `OpportunityChangeForm._can_replace_api_key` lets replace it. The orgs that run or
    supervise an opportunity are left out: they can't replace its key, so a key owner who stays in one of them still
    leaves the key with no one to maintain it.
    """
    return Opportunity.objects.filter(program__in=programs_administered_by(org_ids))
