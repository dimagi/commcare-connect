"""Services that change work areas. Other apps write microplanning models only through these
(see docs/code-organization.md)."""

import logging

import pghistory
from django.db import transaction

from commcare_connect.commcarehq.api import bulk_create_or_update_cases_by_work_areas
from commcare_connect.microplanning.const import HQ_ASSIGN_BULK_CHUNK_SIZE
from commcare_connect.microplanning.models import WorkArea
from commcare_connect.utils.commcarehq_api import CommCareHQAPIException
from commcare_connect.utils.itertools import batched

logger = logging.getLogger(__name__)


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
