import pytest

from commcare_connect.utils.flags import FlagLabels, Flags


@pytest.mark.parametrize("flag", list(Flags))
def test_get_label_covers_every_flag(flag):
    assert FlagLabels.get_label(flag.value) == FlagLabels[flag.name].value


def test_get_label_for_invalid_form_json_rule():
    # The form processor records this code when a rule's question path can't be parsed.
    assert FlagLabels.get_label("form_json_rule_invalid") == "Invalid Rule"
