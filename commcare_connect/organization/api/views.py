from django.core.exceptions import ValidationError as DjangoValidationError
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiExample, OpenApiParameter, extend_schema, extend_schema_view
from oauth2_provider.contrib.rest_framework import TokenMatchesOASRequirements
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from commcare_connect.data_export.pagination import IdKeysetPagination
from commcare_connect.organization.api.serializers import ContactSerializer
from commcare_connect.organization.decorators import HasLLODirectoryManagementAccess
from commcare_connect.organization.filters import ContactFilterSet
from commcare_connect.organization.services import (
    archive_contact,
    contacts_visible_to,
    create_contact,
    restore_contact,
    update_contact,
)

CONTACT_EXAMPLE = {
    "contact_id": "5b0e3c1e-8f0a-4a57-9c1d-2f3e4d5a6b7c",
    "organization": 42,
    "organization_slug": "amani-health",
    "name": "Sam Otieno",
    "title": "Programme Lead",
    "email": "sam@amani.example",
    "phone": "+254 700 000 000",
    "is_main_poc": True,
    "notes": "",
    "is_archived": False,
    "date_created": "2026-11-02T09:15:00Z",
    "date_modified": "2026-12-01T14:30:00Z",
}
CONTACT_WRITE_EXAMPLE = OpenApiExample(
    "New contact",
    value={"organization": 42, "name": "Sam Otieno", "email": "sam@amani.example", "is_main_poc": True},
    request_only=True,
)
CONTACT_RESPONSE_EXAMPLE = OpenApiExample("Contact", value=CONTACT_EXAMPLE, response_only=True)
TOGGLE_HELP = "Pass `on` to turn it on."


class OrganizationAppAPIView(APIView):
    """An organization app endpoint for OAuth tokens of users with `llo_directory_management_access`.

    Reads need the `read` or `export` scope and changes the `write` scope (ADR-0014).
    """

    permission_classes = [IsAuthenticated, TokenMatchesOASRequirements, HasLLODirectoryManagementAccess]
    required_alternate_scopes = {
        "GET": [["read"], ["export"]],
        "POST": [["write"]],
        "PATCH": [["write"]],
    }

    def call_service(self, service, *args, **kwargs):
        """Runs a service, answering its field errors as a 400."""
        try:
            return service(self.request.user, *args, **kwargs)
        except DjangoValidationError as error:
            raise ValidationError(error.message_dict)


class ContactAPIView(OrganizationAppAPIView):
    def get_contact(self):
        return get_object_or_404(contacts_visible_to(self.request.user), contact_id=self.kwargs["contact_id"])


class ContactListView(ContactAPIView):
    @extend_schema(
        summary="List contacts",
        description=(
            "Archived contacts and test organizations' contacts are left out unless their toggle is on. "
            "Pages by last_id."
        ),
        parameters=[
            OpenApiParameter("search", str, description="Matches the contact's name or email, or its organization."),
            OpenApiParameter("countries", int, many=True, description="Country ids of the contact's organization."),
            OpenApiParameter("organization_status", str, many=True, description="Status of the organization."),
            OpenApiParameter("main_poc", str, description=f"Only main points of contact. {TOGGLE_HELP}"),
            OpenApiParameter("archived", str, description=f"Only archived contacts. {TOGGLE_HELP}"),
            OpenApiParameter("organization_test", str, description=f"Test organizations' contacts. {TOGGLE_HELP}"),
            OpenApiParameter("last_id", int, description="Return contacts after this one."),
            OpenApiParameter("page_size", int),
        ],
        responses=ContactSerializer(many=True),
        examples=[OpenApiExample("Page", value={"next": None, "results": [CONTACT_EXAMPLE]}, response_only=True)],
    )
    def get(self, request):
        contacts = contacts_visible_to(request.user).select_related("organization")
        filterset = ContactFilterSet(request.query_params, queryset=contacts)
        if not filterset.is_valid():
            raise ValidationError(filterset.errors)
        paginator = IdKeysetPagination()
        page = paginator.paginate_queryset(filterset.qs, request, view=self)
        return paginator.get_paginated_response(ContactSerializer(page, many=True).data)

    @extend_schema(
        summary="Add a contact",
        request=ContactSerializer,
        responses={201: ContactSerializer},
        examples=[CONTACT_WRITE_EXAMPLE, CONTACT_RESPONSE_EXAMPLE],
    )
    def post(self, request):
        serializer = ContactSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        contact = self.call_service(create_contact, **serializer.validated_data)
        return Response(ContactSerializer(contact).data, status=status.HTTP_201_CREATED)


class ContactDetailView(ContactAPIView):
    @extend_schema(summary="Get a contact", responses=ContactSerializer, examples=[CONTACT_RESPONSE_EXAMPLE])
    def get(self, request, contact_id):
        return Response(ContactSerializer(self.get_contact()).data)

    @extend_schema(
        summary="Change a contact",
        description="Changes only the fields given. An archived contact can't become the main point of contact.",
        request=ContactSerializer(partial=True),
        responses=ContactSerializer,
        examples=[
            OpenApiExample("Change the phone number", value={"phone": "+254 711 000 000"}, request_only=True),
            CONTACT_RESPONSE_EXAMPLE,
        ],
    )
    def patch(self, request, contact_id):
        contact = self.get_contact()
        serializer = ContactSerializer(contact, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        contact = self.call_service(update_contact, contact, **serializer.validated_data)
        return Response(ContactSerializer(contact).data)


class ContactArchiveView(ContactAPIView):
    service = staticmethod(archive_contact)

    @extend_schema(
        summary="Archive a contact",
        description="Archives the contact. It stops being its organization's main point of contact.",
        request=None,
        responses=ContactSerializer,
        examples=[CONTACT_RESPONSE_EXAMPLE],
    )
    def post(self, request, contact_id):
        return Response(ContactSerializer(self.call_service(self.service, self.get_contact())).data)


@extend_schema_view(
    post=extend_schema(
        summary="Restore a contact",
        description="Restores an archived contact. It doesn't become the main point of contact again.",
        request=None,
        responses=ContactSerializer,
        examples=[CONTACT_RESPONSE_EXAMPLE],
    )
)
class ContactRestoreView(ContactArchiveView):
    service = staticmethod(restore_contact)
