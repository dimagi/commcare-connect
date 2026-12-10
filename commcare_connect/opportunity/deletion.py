import logging
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property

import sentry_sdk
from django.apps import apps
from django.db import transaction

from commcare_connect.opportunity.models import Opportunity

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ModelDeletion:
    app_label: str
    model_name: str
    lookup: str

    @cached_property
    def model(self):
        return apps.get_model(self.app_label, self.model_name)

    @cached_property
    def _opp_id_filter(self):
        if self.lookup.endswith("__id") or self.lookup.endswith("_id"):
            return self.lookup
        return f"{self.lookup}__id"

    def queryset(self, opportunity_id):
        return self.model.objects.filter(**{self._opp_id_filter: opportunity_id})

    def delete(self, opportunity_id):
        deleted, _ = self.queryset(opportunity_id).delete()
        return deleted


# Listed in the order of dependencies
OPPORTUNITY_DELETIONS: Sequence[ModelDeletion] = (
    ModelDeletion("opportunity", "CompletedWorkInvoice", "invoice__opportunity"),
    ModelDeletion("opportunity", "CompletedWorkInvoice", "completed_work__opportunity_access__opportunity"),
    ModelDeletion("opportunity", "CompletedModule", "opportunity"),
    ModelDeletion("opportunity", "Assessment", "opportunity"),
    ModelDeletion("opportunity", "Payment", "opportunity_access__opportunity"),
    ModelDeletion("opportunity", "Payment", "payment_unit__opportunity"),
    ModelDeletion("opportunity", "Payment", "invoice__opportunity"),
    ModelDeletion("opportunity", "OpportunityAccess", "opportunity"),
    # Visits with no access survive the step above, and would PROTECT their deliver units
    ModelDeletion("opportunity", "UserVisit", "opportunity"),
    ModelDeletion("opportunity", "DeliverUnit", "opportunity"),
    ModelDeletion("opportunity", "PaymentUnitRate", "payment_unit__opportunity"),
    ModelDeletion("opportunity", "PaymentUnit", "opportunity"),
    ModelDeletion("opportunity", "PaymentInvoice", "opportunity"),
    ModelDeletion("opportunity", "OpportunityVerificationFlags", "opportunity"),
    ModelDeletion("opportunity", "UserInvite", "opportunity"),
    ModelDeletion("opportunity", "FormJsonValidationRules", "opportunity"),
    ModelDeletion("opportunity", "DeliverUnitFlagRules", "opportunity"),
    ModelDeletion("opportunity", "CredentialConfiguration", "opportunity"),
    ModelDeletion("users", "UserCredential", "opportunity"),
    ModelDeletion("opportunity", "LabsRecord", "opportunity"),
)


def delete_opportunity(opportunity_or_id):
    if isinstance(opportunity_or_id, Opportunity):
        opportunity = opportunity_or_id
    else:
        opportunity = Opportunity.objects.get(pk=opportunity_or_id)
    opportunity_id = opportunity.pk
    total_deleted = 0
    try:
        with transaction.atomic():
            for deletion in OPPORTUNITY_DELETIONS:
                deleted = deletion.delete(opportunity_id)
                total_deleted += deleted
                logger.info(
                    "Deleted %s rows from %s",
                    deleted,
                    deletion.model._meta.label,
                )
            logger.info("Deleted %s total rows tied to Opportunity %s", total_deleted, opportunity_id)
            opportunity.delete()
            return True
    except Exception:
        sentry_sdk.capture_exception()
        logger.exception("Failed to delete Opportunity %s", opportunity_id)
        return False
