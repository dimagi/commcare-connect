import json

from commcare_connect.utils.flags import Flags


def test_label_for_invalid_form_json_rule():
    # The form processor records this code when a rule's question path can't be parsed.
    assert Flags("form_json_rule_invalid").label == "Invalid Rule"


def test_flag_is_stored_as_its_code():
    # flag_reason is a JSONField, so a flag must serialize to its plain code.
    assert json.loads(json.dumps([Flags.GPS, "reason"])) == ["gps", "reason"]
