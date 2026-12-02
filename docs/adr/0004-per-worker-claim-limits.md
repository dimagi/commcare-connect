# ADR-0004: Allocate visit limits per worker at claim time

**Status:** Accepted

**Author:** Charl Smit · **Created:** 2026-11-13

**Extends:** [ADR-0003](0003-completed-work-unit-of-payable-work.md)

## Context

An opportunity has a fixed `total_budget` that has to cover what every worker who joins it may earn, including the organization's share (`org_amount`). Workers join at different times, and the program manager needs to give individual workers more or less work than the default without changing the terms for everyone.

## Decision

We will give each worker their own visit limits when they claim an opportunity, and commit the budget for those limits at that moment.

- Claiming creates an `OpportunityClaim` and one `OpportunityClaimLimit` per payment unit, holding the worker's own `max_visits`. `PaymentUnit.max_total` is only the default for new claims.
- The budget committed is `Σ max_visits × (amount + org_amount)` over all claim limits. A claim, or a change to a worker's limits, is refused if it would exceed `total_budget`.
- Anything that commits budget locks the `Opportunity` row, so concurrent claims can't spend the same budget.

The current allocation and adjustment rules are in [Payments and Accrual](../apps/opportunity/PAYMENTS.md#claim-limits-and-budget).

## Consequences

- Changing a payment unit's limits affects only workers who claim afterwards.
- Budget is committed when a worker claims, not when they deliver, so unused allocations hold budget until they are reduced.
- A worker's limit and the payment unit's default can disagree, so anything showing a worker's limit must read their `OpportunityClaimLimit`.
- Organization pay also reduces how many workers a budget can fund.

## Alternatives considered

- Read limits live from `PaymentUnit` — rejected because changing a unit's limits would retroactively change every worker's allocation, and the budget could be exceeded.
- Derive remaining budget from the number of workers the budget allows (`total_budget ÷ per-worker cost`) — rejected because program managers allocate more visits to some workers than the payment unit allows, so the worker count no longer measures committed budget.
- Commit budget on delivery instead of on claim — rejected because it can't guarantee every claimed worker gets paid for their full allocation.
