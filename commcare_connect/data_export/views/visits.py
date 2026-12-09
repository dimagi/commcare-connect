import csv
from collections import defaultdict
from functools import partial

from django.db.models import F

from commcare_connect.data_export.const import (
    ATTACHMENT_FIELDS,
)
from commcare_connect.data_export.serializer import (
    UserVisitDataSerializer,
    UserVisitDataWithAttachmentsSerializer,
)
from commcare_connect.data_export.views.base import (
    STREAM_CHUNK_SIZE,
    OpportunityScopedDataView,
)
from commcare_connect.opportunity.models import (
    AudioAttachment,
    BlobMeta,
    UserVisit,
)
from commcare_connect.utils.file import EchoWriter
from commcare_connect.utils.itertools import batched


class UserVisitDataView(OpportunityScopedDataView):
    serializer_class = UserVisitDataSerializer

    def _requested_attachments(self):
        """The attachment lists the caller opted into, as ``?images=true`` / ``?audio=true``."""
        return [field for field in ATTACHMENT_FIELDS if self.request.query_params.get(field, "").lower() == "true"]

    def get_serializer_class(self, *args, **kwargs):
        attachments = self._requested_attachments()
        if not attachments:
            return UserVisitDataSerializer
        # The view instantiates serializers itself (with and without many=True), so the
        # requested fields are bound here rather than passed through serializer context.
        return partial(UserVisitDataWithAttachmentsSerializer, include=attachments)

    def get_queryset(self, request, opp_id):
        return (
            UserVisit.objects.filter(opportunity=self.opportunity)
            .annotate(username=F("user__username"))
            .select_related("user")
        )

    def post_paginate(self, page):
        self._prefetch_attachments(page, self._requested_attachments())

    def get_data_generator(self, *args, **kwargs):
        serializer_class = self.get_serializer_class()
        # .fields, not .get_fields(): the serializer drops the attachment fields the caller
        # did not ask for, and only the bound .fields reflects that.
        fieldnames = serializer_class().fields.keys()
        writer = csv.DictWriter(EchoWriter(), fieldnames=fieldnames)
        yield writer.writeheader()

        queryset = self.get_queryset(*args, **kwargs)
        attachments = self._requested_attachments()
        visits = queryset.iterator(chunk_size=STREAM_CHUNK_SIZE)

        if not attachments:
            for visit in visits:
                yield writer.writerow(serializer_class(visit).data)
            return

        # Attachments are fetched a batch at a time so each batch costs one query per
        # attachment type instead of one per row.
        for batch in batched(visits, STREAM_CHUNK_SIZE):
            self._prefetch_attachments(batch, attachments)
            for visit in batch:
                yield writer.writerow(serializer_class(visit).data)

    def _prefetch_attachments(self, visits, attachments):
        if "images" in attachments:
            self._prefetch_images(visits)
        if "audio" in attachments:
            self._prefetch_audio(visits)

    def _prefetch_images(self, visits):
        xform_ids = [v.xform_id for v in visits]
        blobs_by_parent = defaultdict(list)
        for blob in BlobMeta.objects.filter(parent_id__in=xform_ids, content_type__startswith="image/"):
            blobs_by_parent[blob.parent_id].append(blob)
        for visit in visits:
            visit._prefetched_images = blobs_by_parent.get(visit.xform_id, [])

    def _prefetch_audio(self, visits):
        # Audio hangs off the visit, not the form, so it is grouped by visit id rather than
        # by xform_id the way images are.
        audio_by_visit = defaultdict(list)
        for attachment in AudioAttachment.objects.filter(user_visit_id__in=[v.pk for v in visits]):
            audio_by_visit[attachment.user_visit_id].append(attachment)
        for visit in visits:
            visit._prefetched_audio = audio_by_visit.get(visit.pk, [])
