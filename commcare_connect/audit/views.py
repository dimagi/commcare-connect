from datetime import timedelta

from django.db.models import F
from django.http import Http404, HttpResponse, HttpResponseBadRequest, StreamingHttpResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import patch_vary_headers
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST
from django_tables2 import RequestConfig

from commcare_connect.audit.calculations import format_value
from commcare_connect.audit.models import AuditReport, AuditReportEntry
from commcare_connect.audit.services import column_specs, stream_audit_report_csv
from commcare_connect.audit.tables import AuditReportEntryTable, AuditReportTable
from commcare_connect.flags.flag_names import WEEKLY_PERFORMANCE_REPORT
from commcare_connect.flags.models import Flag
from commcare_connect.opportunity.exceptions import TaskAlreadyAssignedError
from commcare_connect.opportunity.models import AssignedTask, TaskType
from commcare_connect.organization.decorators import opp_standard_access_required, opportunity_required
from commcare_connect.utils.commcarehq_api import CommCareHQAPIException
from commcare_connect.utils.ocs_api import OcsApiError
from commcare_connect.utils.security_log import log_data_export

DEFAULT_PAGE_SIZE = 25
DEFAULT_TASK_DUE_DAYS = 7


def _require_feature_flag(opportunity):
    try:
        flag = Flag.objects.get(name=WEEKLY_PERFORMANCE_REPORT)
    except Flag.DoesNotExist:
        raise Http404("Weekly performance report is not enabled.")
    enabled = (
        flag.opportunities.filter(pk=opportunity.pk).exists()
        or flag.programs.filter(pk=opportunity.program_id).exists()
    )
    if not enabled:
        raise Http404("Weekly performance report is not enabled for this opportunity.")


@opp_standard_access_required
@opportunity_required
def audit_report_list(request, org_slug, opp_id):
    opportunity = request.opportunity
    _require_feature_flag(opportunity)
    queryset = AuditReport.objects.filter(opportunity=opportunity).select_related("completed_by")

    total_count = queryset.count()
    pending_count = queryset.filter(status=AuditReport.Status.PENDING).count()
    completed_count = queryset.filter(status=AuditReport.Status.COMPLETED).count()

    table = AuditReportTable(queryset, opportunity=opportunity, org_slug=org_slug)
    RequestConfig(request, paginate={"per_page": DEFAULT_PAGE_SIZE}).configure(table)

    path = [
        {"title": _("Opportunities"), "url": reverse("opportunity:list", args=(org_slug,))},
        {
            "title": opportunity.name,
            "url": reverse("opportunity:detail", args=(org_slug, opportunity.opportunity_id)),
        },
        {"title": _("Audits")},
    ]

    return render(
        request,
        "audit/audit_report_list.html",
        {
            "opportunity": opportunity,
            "table": table,
            "total_count": total_count,
            "pending_count": pending_count,
            "completed_count": completed_count,
            "path": path,
        },
    )


@opportunity_required
@opp_standard_access_required
def audit_report_detail(request, org_slug, opp_id, audit_report_id):
    opportunity = request.opportunity
    _require_feature_flag(opportunity)
    report = get_object_or_404(AuditReport, audit_report_id=audit_report_id, opportunity=opportunity)

    all_entries = list(
        report.entries.select_related("opportunity_access__user")
        .annotate(status=F("opportunity_access__userinvite__status"))
        .order_by("opportunity_access__user__name")
    )
    columns_spec = column_specs(all_entries)

    worker_filter_choices = [
        (str(e.opportunity_access_id), e.opportunity_access.user.display_name_with_username()) for e in all_entries
    ]

    selected_workers = request.GET.getlist("worker")
    if selected_workers:
        entries = [e for e in all_entries if str(e.opportunity_access_id) in selected_workers]
    else:
        entries = list(all_entries)

    # If no sorting given, apply default to float workers that need review to the top of the table
    if not request.GET.get("sort"):
        entries.sort(key=lambda e: (not (e.flagged and not e.reviewed), e.opportunity_access.user.name.lower()))

    total_flagged = sum(1 for e in all_entries if e.flagged)
    reviewed_count = sum(1 for e in all_entries if e.flagged and e.reviewed)

    table = AuditReportEntryTable(
        entries,
        opportunity=opportunity,
        report=report,
        columns_spec=columns_spec,
        org_slug=org_slug,
    )
    RequestConfig(request, paginate={"per_page": DEFAULT_PAGE_SIZE}).configure(table)

    path = [
        {"title": _("Opportunities"), "url": reverse("opportunity:list", args=(org_slug,))},
        {
            "title": opportunity.name,
            "url": reverse("opportunity:detail", args=(org_slug, opportunity.opportunity_id)),
        },
        {
            "title": _("Audits"),
            "url": reverse(
                "opportunity:audit:audit_report_list",
                kwargs={"org_slug": org_slug, "opp_id": opportunity.opportunity_id},
            ),
        },
        {"title": f"{report.period_start} – {report.period_end}"},
    ]

    context = {
        "opportunity": opportunity,
        "report": report,
        "table": table,
        "worker_filter_choices": worker_filter_choices,
        "selected_workers": selected_workers,
        "reviewed_count": reviewed_count,
        "total_flagged": total_flagged,
        "can_complete": total_flagged == reviewed_count and report.status == AuditReport.Status.PENDING,
        "path": path,
        "org_slug": org_slug,
    }

    response = render(request, _detail_template(request), context)
    # The same URL serves the full page or just the body, so caches must not mix them up.
    patch_vary_headers(response, ("HX-Request", "HX-History-Restore-Request"))
    return response


def _detail_template(request):
    # The worker filter pushes its URL to history. Going back to one whose snapshot htmx no longer
    # has re-requests it over htmx, and htmx then replaces the whole <body>, so it needs the full page.
    if request.htmx and not request.htmx.history_restore_request:
        return "audit/audit_report_body.html"
    return "audit/audit_report_detail.html"


@opportunity_required
@opp_standard_access_required
def audit_report_task_modal(request, org_slug, opp_id, audit_report_id, entry_id):
    opportunity = request.opportunity
    _require_feature_flag(opportunity)
    report = get_object_or_404(AuditReport, audit_report_id=audit_report_id, opportunity=opportunity)
    entry = get_object_or_404(AuditReportEntry, audit_report_entry_id=entry_id, audit_report=report)

    failed = [
        {"label": r["label"], "value": format_value(r)}
        for r in entry.results.values()
        if r.get("has_sufficient_data") and not r.get("in_range")
    ]
    task_types = TaskType.objects.filter(opportunity=opportunity).order_by("name")

    return render(
        request,
        "audit/audit_report_task_modal.html",
        {
            "opportunity": opportunity,
            "report": report,
            "entry": entry,
            "failed": failed,
            "task_types": task_types,
            "org_slug": org_slug,
        },
    )


@opportunity_required
@opp_standard_access_required
@require_POST
def audit_report_task_action(request, org_slug, opp_id, audit_report_id, entry_id):
    opportunity = request.opportunity
    _require_feature_flag(opportunity)
    report = get_object_or_404(AuditReport, audit_report_id=audit_report_id, opportunity=opportunity)
    entry = get_object_or_404(AuditReportEntry, audit_report_entry_id=entry_id, audit_report=report)

    if report.status == AuditReport.Status.COMPLETED:
        return HttpResponseBadRequest("Report is already completed.")
    if entry.reviewed:
        return HttpResponseBadRequest("Entry has already been reviewed.")

    action = request.POST.get("action")
    if action == "tasks_assigned":
        task_type_ids = request.POST.getlist("task_type_ids")
        task_types = TaskType.objects.filter(pk__in=task_type_ids, opportunity=opportunity)
        due_date = timezone.now().date() + timedelta(days=DEFAULT_TASK_DUE_DAYS)
        assigned, failed = _assign_audit_tasks(task_types, entry.opportunity_access, request.user, due_date)
        if failed:
            return HttpResponseBadRequest(_assignment_result_message(assigned, failed))
        entry.review_action = AuditReportEntry.ReviewAction.TASKS_ASSIGNED
    elif action == "none":
        entry.review_action = AuditReportEntry.ReviewAction.NONE
    else:
        return HttpResponseBadRequest(_("Unknown action."))

    entry.reviewed = True
    entry.save(update_fields=["reviewed", "review_action", "date_modified"])

    response = HttpResponse(status=200)
    response["HX-Trigger"] = "refreshDetail"
    return response


def _assign_audit_tasks(task_types, opportunity_access, assigned_by, due_date):
    assigned = []
    failed = []
    for task_type in task_types:
        try:
            AssignedTask.assign(
                task_type=task_type,
                opportunity_access=opportunity_access,
                due_date=due_date,
                assigned_by=assigned_by,
            )
        except TaskAlreadyAssignedError:
            # Already assigned is the desired end state — treat it as success
            assigned.append(task_type.name)
        except OcsApiError:
            failed.append((task_type.name, _("Chatbot session could not be started")))
        except CommCareHQAPIException:
            failed.append((task_type.name, _("CommCare HQ update failed")))
        else:
            assigned.append(task_type.name)
    return assigned, failed


def _assignment_result_message(assigned, failed):
    parts = []
    if assigned:
        parts.append(_("Assigned: %(names)s.") % {"names": ", ".join(assigned)})
    if failed:
        details = ", ".join(f"{name} ({reason})" for name, reason in failed)
        parts.append(_("Could not assign: %(details)s.") % {"details": details})
    return " ".join(parts)


@opportunity_required
@opp_standard_access_required
@require_POST
def audit_report_complete(request, org_slug, opp_id, audit_report_id):
    opportunity = request.opportunity
    _require_feature_flag(opportunity)
    report = get_object_or_404(AuditReport, audit_report_id=audit_report_id, opportunity=opportunity)

    unreviewed_flagged = report.entries.filter(flagged=True, reviewed=False).exists()
    if unreviewed_flagged:
        return HttpResponseBadRequest("All flagged entries must be reviewed before completing the audit.")

    if report.status != AuditReport.Status.COMPLETED:
        report.status = AuditReport.Status.COMPLETED
        report.completed_by = request.user
        report.completed_date = timezone.now()
        report.save(update_fields=["status", "completed_by", "completed_date", "date_modified"])

    return HttpResponse(status=204)


@opportunity_required
@opp_standard_access_required
@require_GET
def export_audit_report(request, org_slug, opp_id, audit_report_id):
    opportunity = request.opportunity
    _require_feature_flag(opportunity)
    report = get_object_or_404(AuditReport, audit_report_id=audit_report_id, opportunity=opportunity)

    selected_workers = request.GET.getlist("worker")
    filename = f"weekly_performance_report_{opportunity.opportunity_id}_{report.period_start}_{report.period_end}.csv"

    response = StreamingHttpResponse(
        stream_audit_report_csv(report, selected_workers),
        content_type="text/csv",
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    log_data_export("audit_report", opportunity_id=opportunity.pk)
    return response
