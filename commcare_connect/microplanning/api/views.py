from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import JSONParser
from rest_framework.permissions import SAFE_METHODS
from rest_framework.response import Response

from commcare_connect.flags.models import Flag
from commcare_connect.microplanning.api.serializers import MicroplanningStateSerializer
from commcare_connect.microplanning.services import microplanning_enabled, set_microplanning
from commcare_connect.opportunity.api.views.automation import OpportunityPMAPIView


class MicroplanningEnablementView(OpportunityPMAPIView):
    """GET shows whether microplanning is on for the opportunity; PUT {"enabled": true|false} sets it."""

    # JSON only: in a form-encoded body DRF reads a missing boolean as false, which would turn microplanning off.
    parser_classes = [JSONParser]

    @property
    def required_scopes(self):
        return ["read"] if self.request.method in SAFE_METHODS else ["write"]

    @extend_schema(responses={200: MicroplanningStateSerializer, 404: None})
    def get(self, request, opportunity_id):
        return self._state_response(self.get_opportunity())

    @extend_schema(
        request=MicroplanningStateSerializer, responses={200: MicroplanningStateSerializer, 400: None, 404: None}
    )
    def put(self, request, opportunity_id):
        # Check access first, so a caller who may not change it gets a 404 whatever they send.
        opportunity = self.get_opportunity()
        serializer = MicroplanningStateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            set_microplanning(opportunity, serializer.validated_data["enabled"], request.user)
        except Flag.DoesNotExist:
            # Not a 404: that already means the caller can't see the opportunity.
            raise ValidationError("Microplanning isn't set up on this server.")
        return self._state_response(opportunity)

    @staticmethod
    def _state_response(opportunity):
        return Response(MicroplanningStateSerializer({"enabled": microplanning_enabled(opportunity)}).data)
