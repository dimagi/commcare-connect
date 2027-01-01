from django.utils.translation import gettext_lazy as _
from rest_framework import serializers


class DomainOptionsQuerySerializer(serializers.Serializer):
    """The GET params the domain select sends to load its options. While one is missing or malformed the select has
    nothing to load yet."""

    hq_server = serializers.IntegerField()
    api_key = serializers.IntegerField()


class ApplicationOptionsQuerySerializer(DomainOptionsQuerySerializer):
    """The GET params an app select sends to load its options. Each app select sends its own domain select."""

    learn_app_domain = serializers.CharField(required=False, allow_blank=True)
    deliver_app_domain = serializers.CharField(required=False, allow_blank=True)
    # Sent by the Edit page, so the opportunity's own apps stay on offer.
    opportunity = serializers.UUIDField(required=False, default=None)

    def validate(self, data):
        data["domain"] = data.get("learn_app_domain") or data.get("deliver_app_domain")
        if not data["domain"]:
            raise serializers.ValidationError(_("Select a domain."))
        return data
