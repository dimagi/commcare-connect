"""Shared by the map's and the API's assignment tests, so both entry points are held to the same
expectations."""

from contextlib import contextmanager
from dataclasses import dataclass
from unittest.mock import Mock, call, patch

from commcare_connect.microplanning.models import WorkArea, WorkAreaStatus
from commcare_connect.microplanning.tests.factories import WorkAreaFactory
from commcare_connect.opportunity.models import OpportunityAccess
from commcare_connect.opportunity.tests.factories import OpportunityAccessFactory

_SERVICES = "commcare_connect.microplanning.services"


@contextmanager
def patch_pushes():
    """Record both push tasks on one mock, as ``call.assigned(access_id)`` and
    ``call.reassigned(access_id)`` in the order they're queued: new workers first, then previous
    workers, each by id."""
    pushes = Mock()
    with (
        patch(f"{_SERVICES}.send_work_area_assignment_notification.delay", pushes.assigned),
        patch(f"{_SERVICES}.send_work_area_reassignment_notification.delay", pushes.reassigned),
    ):
        yield pushes


@dataclass
class ReassignmentScenario:
    """Worker B is given three areas: one new, one handed over from A, and one B already holds."""

    worker_a: OpportunityAccess
    worker_b: OpportunityAccess
    new_area: WorkArea
    handed_over: WorkArea
    unchanged: WorkArea

    @property
    def assignments(self) -> dict[int, OpportunityAccess]:
        return {wa.id: self.worker_b for wa in (self.new_area, self.handed_over, self.unchanged)}

    @property
    def synced_ids(self):
        """The areas whose worker changes, so HQ is told about them."""
        return {self.new_area.id, self.handed_over.id}

    @property
    def expected_pushes(self):
        return [call.assigned(self.worker_b.id), call.reassigned(self.worker_a.id)]

    def assert_saved(self, response, mock_hq, mock_push):
        """The request succeeded, HQ got only the areas whose worker changed, and both workers were told."""
        assert response.status_code == 200
        assert {wa.id for wa in mock_hq.call_args.args[0]} == self.synced_ids
        assert mock_push.mock_calls == self.expected_pushes
        expected = {
            self.new_area.id: (self.worker_b.id, WorkAreaStatus.NOT_VISITED),
            self.handed_over.id: (self.worker_b.id, WorkAreaStatus.VISITED),
            self.unchanged.id: (self.worker_b.id, WorkAreaStatus.NOT_VISITED),
        }
        assert _saved(expected) == expected


@dataclass
class BlockedScenario:
    """Worker B is given an allowed area and an excluded one, so nothing may be saved."""

    worker_b: OpportunityAccess
    allowed: WorkArea
    excluded: WorkArea

    @property
    def assignments(self) -> dict[int, OpportunityAccess]:
        return {self.allowed.id: self.worker_b, self.excluded.id: self.worker_b}

    @property
    def expected_blocked(self):
        return [{"id": self.excluded.id, "slug": self.excluded.slug, "status": WorkAreaStatus.EXCLUDED}]

    def assert_rejected(self, response, mock_hq, mock_push):
        """The request was refused with the blocked area listed, and nothing was saved or sent."""
        assert response.status_code == 400
        assert response.json()["blocked_work_areas"] == self.expected_blocked
        assert self.excluded.slug in response.json()["error"]
        mock_hq.assert_not_called()
        assert mock_push.mock_calls == []
        expected = {
            self.allowed.id: (None, WorkAreaStatus.UNASSIGNED),
            self.excluded.id: (None, WorkAreaStatus.EXCLUDED),
        }
        assert _saved(expected) == expected


def build_reassignment_scenario(opportunity) -> ReassignmentScenario:
    worker_a = OpportunityAccessFactory(opportunity=opportunity)
    worker_b = OpportunityAccessFactory(opportunity=opportunity)
    return ReassignmentScenario(
        worker_a=worker_a,
        worker_b=worker_b,
        new_area=WorkAreaFactory(opportunity=opportunity, status=WorkAreaStatus.UNASSIGNED),
        handed_over=WorkAreaFactory(
            opportunity=opportunity, opportunity_access=worker_a, status=WorkAreaStatus.VISITED
        ),
        unchanged=WorkAreaFactory(
            opportunity=opportunity, opportunity_access=worker_b, status=WorkAreaStatus.NOT_VISITED
        ),
    )


def build_blocked_scenario(opportunity) -> BlockedScenario:
    return BlockedScenario(
        worker_b=OpportunityAccessFactory(opportunity=opportunity),
        allowed=WorkAreaFactory(opportunity=opportunity, status=WorkAreaStatus.UNASSIGNED),
        excluded=WorkAreaFactory(opportunity=opportunity, status=WorkAreaStatus.EXCLUDED),
    )


def _saved(expected):
    rows = WorkArea.objects.filter(id__in=expected.keys()).values_list("id", "opportunity_access_id", "status")
    return {wa_id: (access_id, status) for wa_id, access_id, status in rows}
