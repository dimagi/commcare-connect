import logging
from unittest.mock import call, patch

import pytest

from commcare_connect.flags.flag_names import MICROPLANNING
from commcare_connect.flags.models import Flag
from commcare_connect.flags.tests.factories import FlagFactory
from commcare_connect.microplanning.exceptions import WorkAreasNotReassignable
from commcare_connect.microplanning.models import WorkArea, WorkAreaStatus
from commcare_connect.microplanning.services import (
    assign_work_areas_and_sync_to_hq,
    microplanning_enabled,
    prepare_work_area_assignments,
    save_work_area_assignments,
    set_microplanning,
)
from commcare_connect.microplanning.tests.factories import WorkAreaFactory
from commcare_connect.microplanning.tests.utils import patch_pushes
from commcare_connect.opportunity.tests.factories import OpportunityAccessFactory
from commcare_connect.utils.commcarehq_api import CommCareHQAPIException


@pytest.fixture
def worker_a(opportunity):
    return OpportunityAccessFactory(opportunity=opportunity)


@pytest.fixture
def worker_b(opportunity):
    return OpportunityAccessFactory(opportunity=opportunity)


@pytest.fixture
def mock_hq():
    with patch("commcare_connect.microplanning.services.bulk_create_or_update_cases_by_work_areas") as mock_hq:
        yield mock_hq


@pytest.fixture
def pushes():
    with patch_pushes() as pushes:
        yield pushes


def _area(opportunity, access=None, status=None):
    if status is None:
        status = WorkAreaStatus.NOT_VISITED if access else WorkAreaStatus.UNASSIGNED
    return WorkAreaFactory(opportunity=opportunity, opportunity_access=access, status=status)


@pytest.mark.django_db
class TestPrepareWorkAreaAssignments:
    def test_first_assignment_becomes_not_visited(self, opportunity, worker_b):
        wa = _area(opportunity)

        plan = prepare_work_area_assignments(opportunity, {wa.id: worker_b})

        assert [w.id for w in plan.to_assign] == [wa.id]
        assert plan.to_assign[0].opportunity_access_id == worker_b.id
        assert plan.to_assign[0].status == WorkAreaStatus.NOT_VISITED
        assert plan.previous == {wa.id: (None, WorkAreaStatus.UNASSIGNED)}

    @pytest.mark.parametrize(
        "status",
        [
            WorkAreaStatus.NOT_VISITED,
            WorkAreaStatus.VISITED,
            WorkAreaStatus.REQUEST_FOR_INACCESSIBLE,
            WorkAreaStatus.EXPECTED_VISIT_REACHED,
        ],
    )
    def test_reassigned_area_keeps_its_status(self, opportunity, worker_a, worker_b, status):
        wa = _area(opportunity, worker_a, status)

        plan = prepare_work_area_assignments(opportunity, {wa.id: worker_b})

        assert plan.to_assign[0].opportunity_access_id == worker_b.id
        assert plan.to_assign[0].status == status
        assert plan.previous == {wa.id: (worker_a.id, status)}

    @pytest.mark.parametrize("status", [WorkAreaStatus.EXCLUDED, WorkAreaStatus.INACCESSIBLE])
    @pytest.mark.parametrize("has_worker", [True, False], ids=["reassign", "first_assignment"])
    def test_blocked_area_rejects_the_whole_request(self, opportunity, status, has_worker):
        worker_a, worker_b = OpportunityAccessFactory.create_batch(2, opportunity=opportunity)
        allowed = _area(opportunity)
        blocked = _area(opportunity, worker_a if has_worker else None, status)

        with pytest.raises(WorkAreasNotReassignable) as exc_info:
            prepare_work_area_assignments(opportunity, {allowed.id: worker_b, blocked.id: worker_b})

        assert [wa.id for wa in exc_info.value.work_areas] == [blocked.id]

    def test_area_that_already_has_the_worker_is_ignored(self, opportunity, worker_a):
        wa = _area(opportunity, worker_a, WorkAreaStatus.VISITED)

        plan = prepare_work_area_assignments(opportunity, {wa.id: worker_a})

        assert plan.to_assign == []
        assert plan.previous == {}
        assert list(plan.work_areas) == [wa.id]

    def test_blocked_area_that_already_has_the_worker_is_ignored(self, opportunity, worker_a):
        wa = _area(opportunity, worker_a, WorkAreaStatus.INACCESSIBLE)

        plan = prepare_work_area_assignments(opportunity, {wa.id: worker_a})

        assert plan.to_assign == []

    def test_status_is_read_from_the_locked_row(self, opportunity, worker_a, worker_b):
        wa = _area(opportunity, worker_a, WorkAreaStatus.NOT_VISITED)
        # A visit arrives after the caller loaded the area: the plan must see the new status.
        WorkArea.objects.filter(pk=wa.pk).update(status=WorkAreaStatus.VISITED)

        plan = prepare_work_area_assignments(opportunity, {wa.id: worker_b})

        assert plan.to_assign[0].status == WorkAreaStatus.VISITED

    def test_areas_of_other_opportunities_are_left_out(self, opportunity, worker_b):
        other = WorkAreaFactory()

        plan = prepare_work_area_assignments(opportunity, {other.id: worker_b})

        assert plan.work_areas == {}
        assert plan.to_assign == []


@pytest.mark.django_db
class TestWorkAreasNotReassignable:
    def test_response_lists_every_blocked_area(self, opportunity):
        work_areas = [_area(opportunity, status=WorkAreaStatus.EXCLUDED) for _ in range(2)]

        data = WorkAreasNotReassignable(work_areas).response_data()

        slugs = f"{work_areas[0].slug}, {work_areas[1].slug}"
        assert data == {
            "error": f"Excluded or inaccessible work areas can't be assigned: {slugs}",
            "blocked_work_areas": [
                {"id": wa.id, "slug": wa.slug, "status": WorkAreaStatus.EXCLUDED} for wa in work_areas
            ],
        }

    def test_message_names_at_most_ten_areas(self, opportunity):
        work_areas = [_area(opportunity, status=WorkAreaStatus.EXCLUDED) for _ in range(11)]

        data = WorkAreasNotReassignable(work_areas).response_data()

        assert len(data["blocked_work_areas"]) == 11
        assert data["error"].endswith(f"{work_areas[9].slug}, …")


@pytest.mark.django_db
@pytest.mark.usefixtures("mock_hq")
class TestSaveWorkAreaAssignments:
    @pytest.fixture
    def save(self, opportunity, org_user_admin, django_capture_on_commit_callbacks):
        """Prepare and save ``assignments``, then run the after-commit callbacks."""

        def save(assignments):
            with django_capture_on_commit_callbacks(execute=True):
                plan = prepare_work_area_assignments(opportunity, assignments)
                return plan, save_work_area_assignments(opportunity, plan, org_user_admin)

        return save

    def test_first_assignment_notifies_only_the_new_worker(self, opportunity, worker_b, pushes, save):
        wa = _area(opportunity)

        save({wa.id: worker_b})

        assert pushes.mock_calls == [call.assigned(worker_b.id)]
        wa.refresh_from_db()
        assert (wa.opportunity_access_id, wa.status) == (worker_b.id, WorkAreaStatus.NOT_VISITED)

    def test_each_worker_is_notified_once(self, opportunity, pushes, save):
        worker_a, worker_b, worker_c = OpportunityAccessFactory.create_batch(3, opportunity=opportunity)
        from_a = [_area(opportunity, worker_a, WorkAreaStatus.VISITED) for _ in range(2)]
        from_c = _area(opportunity, worker_c)

        save({wa.id: worker_b for wa in [*from_a, from_c]})

        assert pushes.mock_calls == [
            call.assigned(worker_b.id),
            call.reassigned(worker_a.id),
            call.reassigned(worker_c.id),
        ]
        for wa in from_a:
            wa.refresh_from_db()
            assert (wa.opportunity_access_id, wa.status) == (worker_b.id, WorkAreaStatus.VISITED)

    def test_nothing_changed_sends_nothing(self, opportunity, mock_hq, pushes, save):
        worker = OpportunityAccessFactory(opportunity=opportunity)
        wa = _area(opportunity, worker)

        save({wa.id: worker})

        mock_hq.assert_not_called()
        assert pushes.mock_calls == []

    def test_pushes_wait_for_the_commit(self, opportunity, org_user_admin, pushes, django_capture_on_commit_callbacks):
        worker_a, worker_b = OpportunityAccessFactory.create_batch(2, opportunity=opportunity)
        wa = _area(opportunity, worker_a)

        with django_capture_on_commit_callbacks() as callbacks:
            save_work_area_assignments(
                opportunity, prepare_work_area_assignments(opportunity, {wa.id: worker_b}), org_user_admin
            )
            assert pushes.mock_calls == []

        assert len(callbacks) == 2
        for callback in callbacks:
            callback()
        assert pushes.mock_calls == [call.assigned(worker_b.id), call.reassigned(worker_a.id)]

    @patch("commcare_connect.microplanning.services.HQ_ASSIGN_BULK_CHUNK_SIZE", 1)
    def test_failed_chunk_keeps_its_old_worker_and_sends_nothing(self, opportunity, mock_hq, pushes, save):
        worker_a, worker_b, worker_c = OpportunityAccessFactory.create_batch(3, opportunity=opportunity)
        saved = _area(opportunity, worker_a, WorkAreaStatus.VISITED)
        failed = _area(opportunity, worker_c, WorkAreaStatus.EXPECTED_VISIT_REACHED)
        # Areas are saved in pk order, one per chunk: the second chunk fails.
        mock_hq.side_effect = [None, CommCareHQAPIException("HQ down")]

        plan, result = save({saved.id: worker_b, failed.id: worker_b})

        assert result["failed_ids"] == [failed.id]
        assert pushes.mock_calls == [call.assigned(worker_b.id), call.reassigned(worker_a.id)]
        unchanged = (worker_c.id, WorkAreaStatus.EXPECTED_VISIT_REACHED)
        in_memory = plan.work_areas[failed.id]
        assert (in_memory.opportunity_access_id, in_memory.status) == unchanged
        failed.refresh_from_db()
        assert (failed.opportunity_access_id, failed.status) == unchanged


@pytest.mark.django_db
class TestAssignWorkAreasAndSyncToHQ:
    @patch("commcare_connect.microplanning.services.HQ_ASSIGN_BULK_CHUNK_SIZE", 2)
    @patch("commcare_connect.microplanning.services.bulk_create_or_update_cases_by_work_areas")
    def test_failed_chunk_rolls_back_only_its_own_rows(self, mock_bulk_hq, org_user_admin, opportunity):
        """A failed HQ chunk rolls back only its own rows; the chunks that synced commit.
        This is the DB/HQ divergence the per-chunk savepoints prevent."""
        access = OpportunityAccessFactory(opportunity=opportunity)
        # Chunk size 2 => the 5 areas split into chunks of 2, 2 and 1; only the middle chunk fails.
        work_areas = WorkAreaFactory.create_batch(5, opportunity=opportunity)
        ok_a, ok_b, fail_a, fail_b, ok_c = work_areas
        for wa in work_areas:
            wa.opportunity_access = access
            wa.status = WorkAreaStatus.NOT_VISITED
        mock_bulk_hq.side_effect = [None, CommCareHQAPIException("HQ down"), None]

        res = assign_work_areas_and_sync_to_hq(opportunity, work_areas, org_user_admin)

        assert [len(call.args[0]) for call in mock_bulk_hq.call_args_list] == [2, 2, 1]
        assert set(res["assigned_ids"]) == {ok_a.id, ok_b.id, ok_c.id}
        assert set(res["failed_ids"]) == {fail_a.id, fail_b.id}

        for wa in (fail_a, fail_b):
            wa.refresh_from_db()
            assert wa.opportunity_access is None
            assert wa.status == WorkAreaStatus.UNASSIGNED
        for wa in (ok_a, ok_b, ok_c):
            wa.refresh_from_db()
            assert wa.opportunity_access == access
            assert wa.status == WorkAreaStatus.NOT_VISITED


@pytest.mark.django_db
@pytest.mark.usefixtures("clear_flag_cache")
class TestMicroplanningEnablement:
    @pytest.fixture
    def microplanning_flag(self):
        return FlagFactory(name=MICROPLANNING)

    @pytest.mark.usefixtures("microplanning_flag")
    def test_enable_and_disable(self, pm_opportunity, user):
        assert not microplanning_enabled(pm_opportunity)
        set_microplanning(pm_opportunity, True, user)
        assert microplanning_enabled(pm_opportunity)
        set_microplanning(pm_opportunity, False, user)
        assert not microplanning_enabled(pm_opportunity)

    @pytest.mark.parametrize(
        "flag_kwargs, set_flag",
        [
            ({}, lambda flag, opp: flag.programs.add(opp.program)),
            ({"everyone": True}, lambda flag, opp: None),
        ],
        ids=["program", "everyone"],
    )
    def test_on_through_program_or_everyone_survives_disable(self, pm_opportunity, user, flag_kwargs, set_flag):
        set_flag(FlagFactory(name=MICROPLANNING, **flag_kwargs), pm_opportunity)
        assert microplanning_enabled(pm_opportunity)
        set_microplanning(pm_opportunity, False, user)
        assert microplanning_enabled(pm_opportunity)

    @pytest.mark.parametrize("org", ["organization", "program_manager_org"])
    def test_organizations_dont_count(self, request, pm_opportunity, org):
        # Waffle checks the org the caller is acting as, so it is on for some callers only.
        FlagFactory(name=MICROPLANNING).organizations.add(request.getfixturevalue(org))
        assert not microplanning_enabled(pm_opportunity)

    def test_enable_without_the_flag(self, pm_opportunity, user):
        with pytest.raises(Flag.DoesNotExist):
            set_microplanning(pm_opportunity, True, user)
        set_microplanning(pm_opportunity, False, user)
        assert not microplanning_enabled(pm_opportunity)

    def test_opportunity_without_program(self, opportunity, user):
        FlagFactory(name=MICROPLANNING)
        assert not microplanning_enabled(opportunity)
        set_microplanning(opportunity, True, user)
        assert microplanning_enabled(opportunity)

    @pytest.mark.usefixtures("microplanning_flag")
    def test_state_is_read_from_the_database(self, pm_opportunity, user):
        assert not microplanning_enabled(pm_opportunity)
        set_microplanning(pm_opportunity, True, user)
        # Neither waffle's flag cache nor Connect's relation cache.
        with (
            patch("waffle.models.get_cache") as waffle_cache,
            patch("commcare_connect.flags.models.get_cache") as relation_cache,
        ):
            assert microplanning_enabled(pm_opportunity)
        waffle_cache.assert_not_called()
        relation_cache.assert_not_called()

    @pytest.mark.usefixtures("microplanning_flag")
    def test_logs_each_request(self, pm_opportunity, user, caplog):
        with caplog.at_level(logging.INFO, logger="commcare_connect.microplanning.services"):
            set_microplanning(pm_opportunity, True, user)
            set_microplanning(pm_opportunity, True, user)
            set_microplanning(pm_opportunity, False, user)
        assert [r.getMessage().split(" for ")[0] for r in caplog.records] == [
            "microplanning set on",
            "microplanning set on",
            "microplanning set off",
        ]
