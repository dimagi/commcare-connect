import ast
import json
from pathlib import Path

from commcare_connect.utils.flags import Flags

APP_ROOT = Path(__file__).resolve().parents[2]
FLAG_CODES = {flag.value for flag in Flags}


def test_label_for_invalid_form_json_rule():
    # The form processor records this code when a rule's question path can't be parsed.
    assert Flags("form_json_rule_invalid").label == "Invalid Rule"


def test_flag_is_stored_as_its_code():
    # flag_reason is a JSONField, so a flag must serialize to its plain code.
    assert json.loads(json.dumps([Flags.GPS, "reason"])) == ["gps", "reason"]


def test_app_code_uses_flags_enum_for_flag_codes():
    """Flag codes must come from the Flags enum, so every stored code is one it knows and can label.

    Flags this in application code (tests and migrations are skipped):
    * a [code, reason] pair, the shape stored in UserVisit.flag_reason
    * a comparison of a code literal with something named like a flag, e.g. ``flag == "gps"``
    """
    offenders = []
    for path in sorted(APP_ROOT.rglob("*.py")):
        if _is_skipped(path):
            continue
        for node in ast.walk(ast.parse(path.read_text(), filename=str(path))):
            if _is_raw_flag_pair(node) or _is_raw_flag_comparison(node):
                offenders.append(f"{path.relative_to(APP_ROOT.parent)}:{node.lineno}: {ast.unparse(node)[:80]}")
    assert not offenders, "Use Flags.<NAME> instead of a raw flag code:\n" + "\n".join(offenders)


def _is_skipped(path):
    parts = path.relative_to(APP_ROOT).parts
    return "tests" in parts or "migrations" in parts or path.name == "conftest.py" or parts == ("utils", "flags.py")


def _is_raw_flag_pair(node):
    if not isinstance(node, ast.List | ast.Tuple) or len(node.elts) != 2:
        return False
    code, reason = node.elts
    return _is_flag_code(code) and (_is_str(reason) or isinstance(reason, ast.JoinedStr))


def _is_raw_flag_comparison(node):
    if not isinstance(node, ast.Compare):
        return False
    operands = [node.left, *node.comparators]
    return any(_is_flag_code(operand) for operand in operands) and any(
        "flag" in ast.unparse(operand).lower() for operand in operands if not _is_str(operand)
    )


def _is_flag_code(node):
    return _is_str(node) and node.value in FLAG_CODES


def _is_str(node):
    return isinstance(node, ast.Constant) and isinstance(node.value, str)
