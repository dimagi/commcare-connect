"""Services that change work areas, and that turn microplanning on or off for an opportunity. Other apps write
microplanning models only through these (see docs/code-organization.md)."""

import logging
from dataclasses import dataclass, field

import pghistory
from django.db import transaction
from django.db.models import Q

from commcare_connect.commcarehq.api import bulk_create_or_update_cases_by_work_areas
from commcare_connect.flags.flag_names import MICROPLANNING
from commcare_connect.flags.models import Flag
from commcare_connect.flags.services import add_opportunity_to_flag, remove_opportunity_from_flag
from commcare_connect.microplanning.const import HQ_ASSIGN_BULK_CHUNK_SIZE
from commcare_connect.microplanning.exceptions import WorkAreasNotReassignable
from commcare_connect.microplanning.models import WorkArea, WorkAreaStatus
from commcare_connect.microplanning.tasks import (
    send_work_area_assignment_notification,
    send_work_area_reassignment_notification,
)
from commcare_connect.utils.commcarehq_api import CommCareHQAPIException
from commcare_connect.utils.itertools import batched

logger = logging.getLogger(__name__)


@dataclass
class WorkAreaAssignmentPlan:
    # Every requested area of the opportunity, locked, including those whose worker doesn't change.
    work_areas: dict[int, WorkArea] = field(default_factory=dict)
    # The areas whose worker changes, with the new worker and status set but not saved.
    to_assign: list[WorkArea] = field(default_factory=list)
    # For each area in to_assign: its worker id and status before the change.
    previous: dict[int, tuple[int | None, str]] = field(default_factory=dict)


def prepare_work_area_assignments(opportunity, assignments) -> WorkAreaAssignmentPlan:
    """Lock the areas in ``assignments`` (work area id to ``OpportunityAccess``) and set their new
    workers in memory.

    Areas that already have the requested worker are skipped. If any other area is excluded or
    inaccessible, raises ``WorkAreasNotReassignable`` so the caller saves nothing. Unassigned areas
    become "not visited"; reassigned ones keep their status. Areas of other opportunities are left out.
    """
    work_areas = (
        WorkArea.objects.filter(opportunity=opportunity).select_for_update().order_by("pk").in_bulk(assignments)
    )
    changing = [wa for wa in work_areas.values() if wa.opportunity_access_id != assignments[wa.id].id]

    blocked = [wa for wa in changing if wa.status in WorkArea.NOT_REASSIGNABLE_STATUSES]
    if blocked:
        raise WorkAreasNotReassignable(blocked)

    plan = WorkAreaAssignmentPlan(work_areas=work_areas, to_assign=changing)
    for wa in changing:
        plan.previous[wa.id] = (wa.opportunity_access_id, wa.status)
        wa.opportunity_access = assignments[wa.id]
        if wa.status == WorkAreaStatus.UNASSIGNED:
            wa.status = WorkAreaStatus.NOT_VISITED
    return plan


def save_work_area_assignments(opportunity, plan: WorkAreaAssignmentPlan, user):
    """Save a plan from ``prepare_work_area_assignments`` and notify the workers after commit.

    Areas in an HQ chunk that fails keep their old worker, in the database and in memory, and
    nobody is notified about them. Each new worker gets one "assigned" push and each previous
    worker one "reassigned" push. Returns the result of ``assign_work_areas_and_sync_to_hq``.
    """
    result = assign_work_areas_and_sync_to_hq(opportunity, plan.to_assign, user)
    failed_ids = set(result["failed_ids"])

    new_access_ids = set()
    previous_access_ids = set()
    for wa in plan.to_assign:
        previous_access_id, previous_status = plan.previous[wa.id]
        if wa.id in failed_ids:
            wa.opportunity_access_id = previous_access_id
            wa.status = previous_status
            continue
        new_access_ids.add(wa.opportunity_access_id)
        if previous_access_id is not None:
            previous_access_ids.add(previous_access_id)

    _notify_after_commit(new_access_ids, send_work_area_assignment_notification)
    _notify_after_commit(previous_access_ids, send_work_area_reassignment_notification)
    return result


def assign_work_areas_and_sync_to_hq(opportunity, work_areas, user):
    """Persist work-area assignments and push the new owners to HQ, one HQ POST per chunk in
    its own savepoint.

    Each ``work_area`` must already have its target ``opportunity_access``/``status`` set in
    memory.
    """
    assigned_ids = []
    failed_ids = []
    pghistory_ctx = dict(reason="assigned", username=user.username, user_email=user.email)

    for batch in batched(work_areas, HQ_ASSIGN_BULK_CHUNK_SIZE):
        chunk = list(batch)
        try:
            with transaction.atomic(), pghistory.context(**pghistory_ctx):
                WorkArea.objects.bulk_update(chunk, ["opportunity_access", "status"])
                bulk_create_or_update_cases_by_work_areas(chunk, opportunity)
        except CommCareHQAPIException as e:
            logger.warning(
                "Failed to sync work area assignment chunk to HQ opp=%s size=%d: %s", opportunity.id, len(chunk), e
            )
            failed_ids.extend(wa.id for wa in chunk)
            continue
        assigned_ids.extend(wa.id for wa in chunk)
    return {"assigned_ids": assigned_ids, "failed_ids": failed_ids}


def update_work_area_statuses(opportunity, work_area_ids):
    """Recalculate the areas' statuses from their visits. Call it inside a transaction: the areas are locked until
    it commits, so a concurrent change such as an exclusion isn't overwritten."""
    work_areas = (
        WorkArea.objects.filter(opportunity=opportunity, pk__in=work_area_ids)
        .select_related("opportunity_access__user")
        .select_for_update(of=("self",))
        .order_by("pk")
    )
    for work_area in work_areas:
        work_area.update_status()


def set_microplanning(opportunity, enabled: bool, user):
    """Turn microplanning on or off for the opportunity itself (see `microplanning_enabled`). Raises
    `Flag.DoesNotExist` when turning it on if the microplanning flag hasn't been created on this server."""
    change = add_opportunity_to_flag if enabled else remove_opportunity_from_flag
    change(MICROPLANNING, opportunity)
    logger.info(
        "microplanning set %s for opportunity %s by user %s",
        "on" if enabled else "off",
        opportunity.opportunity_id,
        user.pk,
    )


def microplanning_enabled(opportunity) -> bool:
    """Whether microplanning is on for the opportunity whoever looks: the flag is on for everyone, or set on the
    opportunity or its program. A flag set on an organization or a user also turns it on, but only for some
    callers, so those aren't counted.

    Reads the database, not waffle's cache, which can hold another request's state until this one commits."""
    on_for_opportunity = Q(everyone=True) | Q(opportunities=opportunity)
    if opportunity.program_id:
        on_for_opportunity |= Q(programs=opportunity.program_id)
    return Flag.objects.filter(on_for_opportunity, name=MICROPLANNING).exists()


def _notify_after_commit(access_ids, push_task):
    for access_id in sorted(access_ids):
        push_task.delay_on_commit(access_id)
