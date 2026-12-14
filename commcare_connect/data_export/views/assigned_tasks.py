import logging

from django.utils.translation import gettext_lazy as _
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.generics import GenericAPIView
from rest_framework.response import Response

from commcare_connect.data_export.serializer import (
    AssignedTaskCreateSerializer,
    AssignedTaskDataSerializer,
    TaskTypeDataSerializer,
)
from commcare_connect.data_export.views.base import (
    BaseDataExportListViewV2,
    OpportunityDataExportView,
    OpportunityPMView,
)
from commcare_connect.opportunity.exceptions import TaskAlreadyAssignedError
from commcare_connect.opportunity.models import (
    AssignedTask,
    TaskType,
)
from commcare_connect.utils.commcarehq_api import CommCareHQAPIException
from commcare_connect.utils.oauth_tokens import TokenRefreshError
from commcare_connect.utils.ocs_api import OcsApiError

logger = logging.getLogger(__name__)


class TaskTypeDataView(OpportunityDataExportView, BaseDataExportListViewV2):
    serializer_class = TaskTypeDataSerializer

    def get_queryset(self, *args, **kwargs):
        # Same set the create-task UI offers. Task types made before TaskType.opportunity
        # existed have it NULL, so filtering on it would hide them.
        return TaskType.objects.filter(app=self.opportunity.deliver_app)


class AssignedTaskDataView(OpportunityDataExportView, BaseDataExportListViewV2):
    serializer_class = AssignedTaskDataSerializer

    def get_queryset(self, *args, **kwargs):
        return AssignedTask.objects.filter(opportunity_access__opportunity=self.opportunity).select_related(
            "task_type", "opportunity_access__user"
        )


class AssignedTaskCreateView(OpportunityPMView, GenericAPIView):
    """Assigns a task to a worker, as the Create Task button does. PM admins only, like that button."""

    serializer_class = AssignedTaskCreateSerializer

    @extend_schema(responses={201: AssignedTaskDataSerializer})
    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            assigned_task = serializer.save()
        except TaskAlreadyAssignedError:
            return Response(
                {"error": _("This task type is already assigned to this worker.")},
                status=status.HTTP_409_CONFLICT,
            )
        except TokenRefreshError:
            return Response(
                {"error": _("Your Open Chat Studio connection has expired. Reconnect it in Connect and try again.")},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except CommCareHQAPIException:
            logger.exception("HQ update failed assigning a task on opportunity %s", self.opportunity.id)
            return Response(
                {"error": _("Task creation failed: could not update CommCare HQ. Please try again.")},
                status=status.HTTP_502_BAD_GATEWAY,
            )
        except OcsApiError:
            logger.exception("Failed to start the OCS session for a task on opportunity %s", self.opportunity.id)
            return Response(
                {"error": _("Task creation failed: could not start the chatbot session. Please try again.")},
                status=status.HTTP_502_BAD_GATEWAY,
            )
        return Response(AssignedTaskDataSerializer(assigned_task).data, status=status.HTTP_201_CREATED)
