from enum import Enum

from django.db import models

from commcare_connect.opportunity.models import FormJsonValidationRules


class Flags(models.TextChoices):
    """Why a visit was flagged. The value is the code stored in UserVisit.flag_reason; the label is shown to users.

    Look up the label for a stored code with ``Flags(code).label``.
    """

    DUPLICATE = "duplicate", "Duplicate"
    GPS = "gps", "GPS"
    LOCATION = "location", "Location"
    # legacy: feature removed, kept so historical flag_reason data still resolves
    CATCHMENT = "catchment", "Catchment"
    FORM_SUBMISSION_PERIOD = "form_submission_period", "Off Hours"
    ATTACHMENT_MISSING = "attachment_missing", "No Attachment"
    DURATION = "duration", "Duration"
    FORM_VALUE_NOT_FOUND = "form_value_not_found", "Missing Form Value"
    FORM_JSON_RULE_INVALID = "form_json_rule_invalid", "Invalid Rule"
    USER_SUSPENDED = "user_suspended", "User Suspended"
    PENDING_TASK = "pending_task", "Pending Task"


class FlagDescription(Enum):
    DUPLICATE = "A beneficiary with the same identifier already exists"
    GPS = "GPS data is missing"
    LOCATION = "Visit location is too close to another visit"
    CATCHMENT = "Visit outside worker catchment areas"  # legacy: feature removed, kept for historical flag_reason data
    FORM_SUBMISSION_PERIOD = "Form was submitted before the start time"
    ATTACHMENT_MISSING = "Form was submitted without attachements."
    DURATION = "The form was completed too quickly."
    FORM_JSON_RULE_INVALID = "A validation rule has an invalid question path and could not be checked."
    USER_SUSPENDED = "This user is suspended from the opportunity."
    PENDING_TASK = "Worker has an incomplete assigned task."

    @staticmethod
    def FORM_VALUE_NOT_FOUND(form_json_rule: FormJsonValidationRules):
        return [Flags.FORM_VALUE_NOT_FOUND, f"Form does not satisfy {form_json_rule.name} validation rule."]
