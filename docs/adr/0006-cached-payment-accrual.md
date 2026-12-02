# ADR-0006: Cache completion counts and accrued payment on CompletedWork

**Status:** Accepted

**Author:** Charl Smit · **Created:** 2026-11-13

**Extends:** [ADR-0003](0003-completed-work-unit-of-payable-work.md)

## Context

How many times a `CompletedWork` was completed and approved depends on every visit of the work, its payment unit's deliver units and its child payment units (ADR-0003). Computing that on read takes several queries per work. Worker progress, payment reports, exports and invoicing all need it across thousands of works, and computing it inside web requests made accrual time out.

## Decision

We will store the computed counts and amounts on each work, and recalculate them whenever something that affects them changes.

- `CompletedWork` stores `saved_completed_count`, `saved_approved_count`, `saved_payment_accrued`, `saved_org_payment_accrued` and their `_usd` equivalents. `OpportunityAccess.payment_accrued` stores the sum of the worker's `saved_payment_accrued`.
- Every action that changes a visit's or work's status triggers a recalculation for the affected worker, and a nightly task recalculates as a backstop.
- Recalculation for one worker holds a Redis lock per `OpportunityAccess`, with a timeout.
- Code that loops over many works reads the `saved_*` fields, not the live properties.

What triggers a recalculation, and the full and incremental modes, are in [Payments and Accrual](../apps/opportunity/PAYMENTS.md#when-accrual-is-recalculated).

## Consequences

- Reports, exports and invoicing read stored values, so they cost one query regardless of how many visits a work has.
- A new code path that changes visit or work status must trigger a recalculation, or the cached values go stale without any error.
- A changed `PaymentUnit.amount` or `org_amount` reaches already-cached works only on their next full recalculation.
- The live properties remain on the model for single-work reads, so the same number has two sources that can disagree.
- Recalculation runs inside the form receiver's request, so a worker with many works makes form receipt slower.
- If the Redis lock's timeout expires mid-recalculation, two recalculations can overlap and the later write wins; the next full recalculation corrects it. [ADR-0005](0005-visit-status-at-ingest.md) rejected this kind of lock for limit checks, where an overlap exceeds a limit instead of leaving a stale cache.

## Alternatives considered

- Compute counts and accrual on read — rejected because it took several queries per work and made accrual time out in web requests.
- Only cache the per-worker total (`OpportunityAccess.payment_accrued`) — rejected because reports and invoicing need the amounts per work and in USD.
