from django.db.models import F, Q
from rest_framework import status
from rest_framework.exceptions import NotFound
from rest_framework.generics import ListCreateAPIView
from rest_framework.response import Response

from commcare_connect.data_export.serializer import (
    LabsRecordDataSerializer,
)
from commcare_connect.data_export.views.base import (
    BaseDataExportView,
    get_opportunity_or_404,
)
from commcare_connect.opportunity.models import (
    LabsRecord,
)
from commcare_connect.organization.models import Organization
from commcare_connect.program.models import Program
from commcare_connect.users.models import User


class LabsRecordDataView(BaseDataExportView, ListCreateAPIView):
    serializer_class = LabsRecordDataSerializer

    def _check_get_permissions(self, request):
        params = request.query_params
        if params.get("opportunity_id"):
            opp_id = params.get("opportunity_id")
            self.opportunity = get_opportunity_or_404(request.user, opp_id)
        elif params.get("program_id"):
            program_id = params.get("program_id")
            self.program = _get_program_or_404(request.user, program_id)
        elif params.get("organization_id"):
            org_id = params.get("organization_id")
            self.organization = _get_org_or_404(request.user, org_id)
        else:
            self.public = True

    def _check_edit_permissions(self, request):
        data = request.data
        many = isinstance(data, list)
        if not many:
            data = [data]
        self.data = data
        opps = set()
        orgs = set()
        programs = set()
        for item in self.data:
            if item.get("opportunity_id"):
                opps.add(item["opportunity_id"])
            if item.get("program_id"):
                programs.add(item["program_id"])
            if item.get("organization_id"):
                orgs.add(item["organization_id"])
            if not any(item.get(k) for k in ("opportunity_id", "program_id", "organization_id")) and item.get("id"):
                # No explicit scope provided — resolve ownership from the existing record so that a
                # bare {"id": N} cannot bypass the ownership check and target any record by raw PK.
                try:
                    record = LabsRecord.objects.get(pk=item["id"])
                except LabsRecord.DoesNotExist:
                    raise NotFound()
                if record.opportunity_id:
                    opps.add(record.opportunity_id)
                elif record.program_id:
                    programs.add(record.program_id)
                elif record.organization_id:
                    orgs.add(record.organization_id)
        for opp_id in opps:
            get_opportunity_or_404(request.user, opp_id)
        for program_id in programs:
            _get_program_or_404(request.user, program_id)
        for org_id in orgs:
            _get_org_or_404(request.user, org_id)

    def check_permissions(self, request):
        super().check_permissions(request)
        if request.method == "GET":
            self._check_get_permissions(request)
        elif request.method in ["POST", "DELETE"]:
            self._check_edit_permissions(request)

    def get_queryset(self):
        filters = {}
        query_params = self.request.query_params.copy()
        for key, value in query_params.items():
            filters[key] = value
        queryset = LabsRecord.objects.filter(**filters)
        if hasattr(self, "public"):
            queryset = queryset.filter(public=self.public)
        if hasattr(self, "opportunity"):
            queryset = queryset.filter(opportunity=self.opportunity)
        if hasattr(self, "program"):
            queryset = queryset.filter(program=self.program)
        if hasattr(self, "organization"):
            queryset = queryset.filter(organization=self.organization)
        queryset = queryset.annotate(
            username=F("user__username"),
        )
        return queryset

    def create(self, request, *args, **kwargs):
        # Handles upsert (update or create) for LabsRecord via JSON data

        instances = []
        for item in self.data:
            item = item.copy()
            username = item.pop("username", None)
            user = None
            if username:
                user = User.objects.get(username=username)
                item["user"] = user
            pk = item.pop("id", None)
            obj, created = LabsRecord.objects.update_or_create(defaults=item, **{"id": pk})
            instances.append(obj)
        serializer = self.get_serializer(instances, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

    def delete(self, request, *args, **kwargs):
        ids = [item["id"] for item in self.data]
        user = request.user
        accessible_ids = (
            LabsRecord.objects.filter(
                Q(opportunity__organization__memberships__user=user)
                | Q(opportunity__program__organization__memberships__user=user)
                | Q(program__organization__memberships__user=user)
                | Q(organization__memberships__user=user)
                | Q(opportunity__isnull=True, program__isnull=True, organization__isnull=True),
                pk__in=ids,
            )
            .distinct()
            .values_list("pk", flat=True)
        )
        LabsRecord.objects.filter(pk__in=accessible_ids).delete()
        return Response(status=status.HTTP_200_OK)


def _get_program_or_404(user, program_id):
    try:
        return (
            Program.objects.filter(
                organization__memberships__user=user,
                id=program_id,
            )
            .distinct()
            .get()
        )
    except Program.DoesNotExist:
        raise NotFound()


def _get_org_or_404(user, org_id):
    try:
        return (
            Organization.objects.filter(
                memberships__user=user,
                id=org_id,
            )
            .distinct()
            .get()
        )
    except Organization.DoesNotExist:
        raise NotFound()
