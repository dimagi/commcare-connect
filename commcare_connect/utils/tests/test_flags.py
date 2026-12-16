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
    """Fail if application code writes a visit flag code as a plain string instead of using ``Flags``.

    Pages look up each stored code with ``Flags(code).label``, which raises ValueError for a code
    that isn't in ``Flags``. Writing codes as ``Flags.GPS`` rather than ``"gps"`` means a code
    missing from the enum raises AttributeError where the flag is created, which tests catch,
    instead of being stored and failing later as a 500 on a page.

    The test parses every .py file under commcare_connect/ and reports two patterns:
    * a two-item list or tuple of a code string and a reason string, such as
      ``["gps", "GPS data is missing"]``; this is the shape of each entry in UserVisit.flag_reason
    * a comparison between a code string and an expression whose source contains "flag", such
      as ``flag == "gps"`` or ``flag[0] != "duplicate"``

    The "flag" name check keeps out words that are also field or status names, such as
    ``status == "duplicate"``. Tests, migrations, conftest.py and utils/flags.py (where the codes
    are defined) are skipped.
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
