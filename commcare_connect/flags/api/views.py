from django.utils.functional import cached_property
from drf_spectacular.utils import extend_schema
from oauth2_provider.contrib.rest_framework import IsAuthenticatedOrTokenHasScope
from rest_framework.exceptions import NotFound
from rest_framework.parsers import JSONParser
from rest_framework.permissions import SAFE_METHODS
from rest_framework.response import Response
from rest_framework.views import APIView

from commcare_connect.flags.access import can_toggle, toggleable_flags
from commcare_connect.flags.api.serializers import FlagStateSerializer, ToggleableFlagSerializer
from commcare_connect.flags.services import FlagNotFound, disable_flag, enable_flag, flag_enabled
from commcare_connect.opportunity.models import Opportunity
from commcare_connect.utils.security_log import log_denied_as_not_found


class FlagListView(APIView):
    permission_classes = [IsAuthenticatedOrTokenHasScope]
    required_scopes = ["read"]

    @extend_schema(
        description="The feature flags the caller may turn on or off, and for which opportunities.",
        responses={200: ToggleableFlagSerializer(many=True)},
    )
    def get(self, request):
        return Response(ToggleableFlagSerializer(toggleable_flags(request.user), many=True).data)


class FlagToggleView(APIView):
    """GET shows whether the flag is on for the opportunity, PUT {"enabled": true|false} sets it on the opportunity
    itself and answers whether it is now on. PUT can be repeated safely. An opportunity or flag the caller may not
    toggle, or a flag that doesn't exist, is a 404."""

    permission_classes = [IsAuthenticatedOrTokenHasScope]
    # JSON only: in a form-encoded body DRF reads a missing boolean as false, which would turn the flag off.
    parser_classes = [JSONParser]

    @property
    def required_scopes(self):
        return ["read"] if self.request.method in SAFE_METHODS else ["write"]

    @extend_schema(responses={200: FlagStateSerializer, 404: None})
    def get(self, request, flag_name, opportunity_id):
        return self._respond(flag_enabled(flag_name, self.opportunity))

    @extend_schema(request=FlagStateSerializer, responses={200: FlagStateSerializer, 400: None, 404: None})
    def put(self, request, flag_name, opportunity_id):
        # Check access first, so a caller who may not toggle gets a 404 whatever they send.
        opportunity = self.opportunity
        serializer = FlagStateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        if serializer.validated_data["enabled"]:
            enable_flag(flag_name, opportunity, request.user)
        else:
            disable_flag(flag_name, opportunity, request.user)
        # Not the requested value: a disable leaves the flag on when its program or an organization has it.
        return self._respond(flag_enabled(flag_name, opportunity))

    def handle_exception(self, exc):
        # The caller may toggle this flag, so a missing flag is a plain 404, not a refusal.
        if isinstance(exc, FlagNotFound):
            exc = NotFound()
        return super().handle_exception(exc)

    @cached_property
    def opportunity(self):
        # The access check reads the program.
        opportunity = (
            Opportunity.objects.select_related("program").filter(opportunity_id=self.kwargs["opportunity_id"]).first()
        )
        if opportunity is None:
            # Nothing was refused, so this isn't logged as a refusal.
            raise NotFound()
        if not can_toggle(self.request.user, self.kwargs["flag_name"], opportunity):
            log_denied_as_not_found()
            raise NotFound()
        return opportunity

    @staticmethod
    def _respond(enabled):
        return Response(FlagStateSerializer({"enabled": enabled}).data)
