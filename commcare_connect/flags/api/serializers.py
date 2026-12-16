from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

ENABLED_HELP = (
    "Whether the flag is on for this opportunity: set on it, its program, its organization or its supervising "
    "organization. A PUT sets it on the opportunity itself."
)


class FlagStateSerializer(serializers.Serializer):
    enabled = serializers.BooleanField(help_text=ENABLED_HELP)


class ToggleableOpportunitySerializer(serializers.Serializer):
    id = serializers.UUIDField(source="opportunity_id")
    name = serializers.CharField()
    enabled = serializers.BooleanField(help_text=ENABLED_HELP)


# The field is either the string "any" or a list, which drf-spectacular can't infer from a method field.
OPPORTUNITIES_SCHEMA = {
    "oneOf": [
        {"type": "string", "enum": ["any"]},
        {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string", "format": "uuid"},
                    "name": {"type": "string"},
                    "enabled": {"type": "boolean"},
                },
                "required": ["id", "name", "enabled"],
            },
        },
    ]
}


class ToggleableFlagSerializer(serializers.Serializer):
    name = serializers.CharField()
    opportunities = serializers.SerializerMethodField(
        help_text='"any" when the user may toggle this flag on any opportunity. Otherwise the opportunities '
        "they may toggle it on, and whether it is on for each."
    )

    @extend_schema_field(OPPORTUNITIES_SCHEMA)
    def get_opportunities(self, flag):
        if flag.opportunities is None:
            return "any"
        return ToggleableOpportunitySerializer(flag.opportunities, many=True).data
