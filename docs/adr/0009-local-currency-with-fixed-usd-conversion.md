# ADR-0009: Price work in local currency and fix its USD value at a known date

**Status:** Accepted

**Author:** Charl Smit · **Created:** 2026-11-13

**Extends:** [ADR-0008](0008-record-payments-not-move-money.md)

## Context

Workers are paid in their own country's currency, but funders and program managers compare opportunities across countries in USD. Exchange rates move, so converting at today's rate would change historical reports every day and drift away from what was actually paid.

## Decision

We will set prices and budgets in the opportunity's currency, and store USD values converted once, at a rate tied to a date that doesn't change.

- `PaymentUnit.amount`, `PaymentUnit.org_amount` and `Opportunity.total_budget` are whole numbers in the opportunity's currency, taken from its program.
- Rates are stored in `ExchangeRate` per currency and date.
- Accruals, invoice line items and payments each store a USD amount next to the local amount. Each is converted at a date that doesn't change for that kind of value. Each `CompletedWorkInvoice` stores the rate it used.

Which date each kind of value uses is in [Payments and Accrual](../apps/opportunity/PAYMENTS.md), under accrual calculation, worker payments and service delivery invoices.

## Consequences

- Historical USD figures don't change when rates move.
- The same work can have different USD values for accrued, invoiced and paid, so reports must say which one they show.
- Prices can't have fractions of the local currency unit.
- Converting for a currency and date with no stored rate makes a synchronous call to the rates service.

## Alternatives considered

- Convert at today's rate on display — rejected because historical reports would change daily and diverge from what was paid.
- Store prices in USD and convert to local currency for payment — not chosen; workers are paid fixed local amounts.
