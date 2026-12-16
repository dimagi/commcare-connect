from rest_framework import serializers
from rest_framework.fields import empty


class StrictBooleanField(serializers.BooleanField):
    """Accepts only JSON true and false. BooleanField also reads strings such as "off" or "yes" and the numbers
    0 and 1 as booleans, so a typo could turn a feature off."""

    # BooleanField reads a value missing from a form body as false. An empty form body skips the JSON parser,
    # so without this a PUT with no body would turn the feature off.
    default_empty_html = empty

    def to_internal_value(self, data):
        if not isinstance(data, bool):
            self.fail("invalid", input=data)
        return data


class MicroplanningStateSerializer(serializers.Serializer):
    enabled = StrictBooleanField(
        help_text="Whether microplanning is on for this opportunity: set on it or its program, or on for everyone. "
        "A PUT sets it on the opportunity itself."
    )
