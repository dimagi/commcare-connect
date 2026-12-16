from rest_framework import serializers


class StrictBooleanField(serializers.BooleanField):
    """Accepts only JSON true and false. BooleanField also reads strings such as "off" or "yes" and the numbers
    0 and 1 as booleans, so a typo could turn a feature off."""

    def to_internal_value(self, data):
        if not isinstance(data, bool):
            self.fail("invalid", input=data)
        return data


class MicroplanningStateSerializer(serializers.Serializer):
    enabled = StrictBooleanField(
        help_text="Whether microplanning is on for this opportunity: set on it, its program or its organization. "
        "A PUT sets it on the opportunity itself."
    )
