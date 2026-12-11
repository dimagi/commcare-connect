import copy
from dataclasses import dataclass

from django.core.files.storage import storages
from django.http import FileResponse
from rest_framework import status
from rest_framework.exceptions import NotFound
from rest_framework.response import Response

from commcare_connect.data_export.views.base import (
    OpportunityDataExportView,
)
from commcare_connect.opportunity.models import (
    AudioAttachment,
    BlobMeta,
    UserVisit,
)


class AttachmentView(OpportunityDataExportView):
    """Streams one attachment of a visit in this opportunity — image, audio or any other
    attachment the form carried — identified by the ``blob_id`` the visit export reports."""

    def get(self, request, *args, **kwargs):
        scoped = _get_scoped_attachment(request, self.opportunity)
        attachment = storages["default"].open(scoped.blob_id)
        return FileResponse(attachment, filename=scoped.name, content_type=scoped.content_type)


class AttachmentSignedUrlView(OpportunityDataExportView):
    def get(self, request, *args, **kwargs):
        scoped = _get_scoped_attachment(request, self.opportunity)
        if not _default_storage_supports_signed_urls():
            return Response(status=status.HTTP_501_NOT_IMPLEMENTED)
        return Response({"attachment_signed_url": _get_attachment_signed_url(scoped.blob_id)})


@dataclass(frozen=True)
class ScopedAttachment:
    """A stored attachment the caller is allowed to read, from either attachment model."""

    blob_id: str
    name: str
    content_type: str | None


def _get_scoped_attachment(request, opportunity):
    """Resolve the ``blob_id`` query param to an attachment of a visit in ``opportunity``.

    Attachments live in one of two models: images and other form attachments are ``BlobMeta``
    rows keyed by the form they came from, while audio is an ``AudioAttachment`` row keyed by
    the visit (see ``_save_attachment`` in ``opportunity.tasks``). ``blob_id`` is unique across
    both, so the caller needs to know only the id, not which model holds it.
    """
    blob_id = request.query_params["blob_id"]
    blob_meta = BlobMeta.objects.filter(blob_id=blob_id).first()
    if blob_meta is not None:
        # A form with several deliver units creates one UserVisit per unit, all sharing the xform_id.
        if not UserVisit.objects.filter(xform_id=blob_meta.parent_id, opportunity=opportunity).exists():
            raise NotFound()
        return ScopedAttachment(blob_meta.blob_id, blob_meta.name, blob_meta.content_type)

    audio = AudioAttachment.objects.filter(blob_id=blob_id, user_visit__opportunity=opportunity).first()
    if audio is None:
        raise NotFound()
    return ScopedAttachment(audio.blob_id, audio.name, audio.content_type)


# Signed URLs are consumed by a follow-up request made immediately after issuance.
ATTACHMENT_SIGNED_URL_EXPIRY = 60 * 10  # seconds (10 minutes)


def _default_storage_supports_signed_urls():
    """True when the default storage is S3-backed and can produce a portable signed URL.

    django-storages is a production-only dependency, so it may be absent entirely; when it
    is, there is no S3 backend and therefore no portable URL.
    """
    try:
        from storages.backends.s3boto3 import S3Boto3Storage
    except ImportError:
        return False
    return isinstance(storages["default"], S3Boto3Storage)


def _get_attachment_signed_url(blob_id, expire=ATTACHMENT_SIGNED_URL_EXPIRY):
    """Return a pre-signed GET URL for ``blob_id`` in the default (S3) storage.

    Caller must guard with ``_default_storage_supports_signed_urls()`` first.
    """
    # Create a storage handler which allows pre-authed url's, retaining the existing
    # config of the default handler.
    signed_storage = copy.copy(storages["default"])
    signed_storage.querystring_auth = True
    return signed_storage.url(blob_id, expire=expire, http_method="GET")
