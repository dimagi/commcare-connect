# Opportunity App

The opportunity app is the core domain of Connect. It manages paid programs where mobile users learn skills and deliver health services in exchange for payment.

## Key Concepts

- **Opportunity** — A paid program created by an organization. It has a learn app (training), a deliver app (fieldwork), a budget, and a time window. Behind the `learn_less_opportunities` flag a Program Manager can leave out the learn app; a learn-less opportunity gets no learning credential, and its Learn app choice locks once a Connect Worker joins.
- **OpportunityAccess** — Links a user to an opportunity. Tracks their journey: invited → accepted → learning → claimed → delivering → paid.
- **OpportunityClaim** — Created when a user commits to delivering work. Allocates visit limits per payment unit.
- **PaymentUnit** — Defines what a user gets paid for and how much. Can be hierarchical (parent/child). A unit's start date locks once it has payable visits; before that it can't move to a past date or be cleared. A unit's dates must fall within its opportunity's dates. An opportunity's start date can't move to a past date, and locks once it has passed, or on the day itself once a non-trial visit exists. Its end date can't move to a past date either.
- **PaymentUnitRate** — Pay rate history of a payment unit, one row per pay rate. Rows are never deleted except with their opportunity. Every unit gets an Initial Pay Rate row when created.
- **DeliverUnit** — A type of form submission within a delivery app (e.g., "household visit", "follow-up").
- **Task** — A named task within a learn/deliver app, distinct from a LearnModule.
- **TaskUnit** — A task module from the delivery app XML. A task unit links to a task.
- **UserVisit** — A single form submission from a mobile user during delivery.
- **CompletedWork** — Aggregates visits for a specific entity (beneficiary) and payment unit. Tracks approval status and payment.
- **AssignedTask** — Tracks completion of individual tasks by a user (assigned → completed).
- **Payment** — A confirmed payment to a user for approved work.
- **PaymentInvoice** — An invoice for an opportunity. Tracks status through NM/PM review workflow and links to completed work and payments.
- **BilledEntity** — An entity invoices are billed to (`PaymentInvoice.bill_to`, `PROTECT`). Exactly one active default always exists (seeded as Dimagi, Inc.), and new invoices without a choice get it. Once an invoice uses an entity, its name and address are frozen. Managed on Internal Features: used entities can only be deactivated, unused ones can be edited or deleted, and the default can't be deactivated or deleted. The default moves with the list's Make default button.

## User Journey

```text
Invited → Accepted → Learning → Claimed → Delivering → Paid
```

### 1. Invitation

An organization invites mobile users to an opportunity. This creates an access record and sends an SMS with an invite link.

### 2. Acceptance

The user clicks the invite link and accepts the opportunity.

### 3. Learning

The user opens the learn app in CommCare. Forms submitted in CommCare HQ are sent to Connect via the form receiver. Each completed module and assessment is recorded. Once all modules are complete, the user can proceed to claiming.

### 4. Claiming

After completing learning, the user claims the opportunity via the API. This allocates their share of the budget as visit limits per payment unit. A CommCareHQ mobile worker account is created if one doesn't exist.

On a learn-less opportunity there is no learning step, so "Start learning" never runs and the invite is still open when the worker claims. Claiming therefore also accepts the invite (`OpportunityAccess.accept_invite`), in the same transaction as the claim. `date_learn_started` stays empty.

Workers who haven't claimed get one "Claim your job" push notification (action `ccc_generic_opportunity` with `key: "claim_reminder"`, `opportunity_uuid` and `require_app_sync: "false"`) from the daily `send_notification_inactive_users` task. It goes out on the first run at least 3 days after they could first claim: the invite (`invited_date`) on a learn-less opportunity, or finishing learning (`completed_learn_date`) on one with a Learn app. `OpportunityAccess.claim_reminder_sent_at` is set only after ConnectID accepts the batch, so each worker gets it at most once per opportunity, and a missed or failed run leaves it due for the next run. Workers who had finished learning before this reminder was added were marked as already reminded by migration `0165`. The "Resume your learning" and delivery reminders still go out only on the exact 3rd and 2nd day after the worker's last activity.

### Learn-less opportunities on the phone

This is the contract the mobile app builds on. There is no new API version: every version gets the same responses (see "Why no new phone API version" in the optional Learn apps design doc, CCCT-2963).

- `GET /api/opportunity/` lists learn-less opportunities like any other, with `learn_app: null` and `learn_progress: null`; every other field is as for any opportunity. The `learn_less_opportunities` flag isn't checked here: it decides who can create a learn-less opportunity, and once one exists its workers need to see it. Opportunities with a Learn app don't change.
- `POST /api/opportunity/<id>/claim` returns the same responses as for any opportunity (`201`, `200 OPPORTUNITY_ALREADY_CLAIMED` when already claimed, `400 OPPORTUNITY_FULL` / `OPPORTUNITY_ENDED`, `400`/`502 FAILED_USER_CREATE`), and on a learn-less opportunity also accepts the invite. Because the claim is the only call that creates a learn-less worker's HQ user, an "already claimed" retry on a learn-less opportunity tries again and can return `FAILED_USER_CREATE` instead of `200`.
- `POST /users/start_learn_app/` returns `400 {"error_code": "NO_LEARN_APP"}` for a learn-less opportunity, before it creates an HQ user or accepts the invite.
- `GET /api/opportunity/<id>/learn_progress` returns empty `completed_modules` and `assessments`.

### 5. Delivery

The user submits forms through the deliver app in CommCare. Each form submission is processed into a visit record, checked against verification flags, and aggregated into completed work. Payment amounts are calculated and cached.

### 6. Payment

Approved work accrues payment. Payments can be distributed manually via CSV upload or through the invoicing workflow. See [PAYMENTS.md](PAYMENTS.md) for how accrual is calculated and how invoicing works.

## Verification Flags

When a delivery form is received, it is checked against the opportunity's `OpportunityVerificationFlags`. Any failures are stored in `UserVisit.flag_reason` as a JSON list, and `UserVisit.flagged` is set to `True`.

| Flag                     | Check                            | Configured on                  |
| ------------------------ | -------------------------------- | ------------------------------ |
| `duplicate`              | Entity already visited           | `OpportunityVerificationFlags` |
| `gps`                    | GPS location missing             | `OpportunityVerificationFlags` |
| `location`               | Visit too close to another visit | `OpportunityVerificationFlags` |
| `form_submission_period` | Outside allowed time window      | `OpportunityVerificationFlags` |
| `duration`               | Form completed too quickly       | `DeliverUnitFlagRules`         |
| `attachment_missing`     | Required attachments missing     | `DeliverUnitFlagRules`         |
| `form_value_not_found`   | Custom form validation failed    | `FormJsonValidationRules`      |
| `user_suspended`         | User is suspended                | `OpportunityAccess.suspended`  |
| `pending_task`           | Worker has an incomplete task    | Always on (`AssignedTask`)     |

Flag codes are defined in `commcare_connect/utils/flags.py`. It also keeps `catchment`, whose check has been removed, so that old `flag_reason` values still have a label. `user_suspended` and `pending_task` reject the visit outright; see the visit status table in `../form_receiver/README.md`. If `auto_approve_visits` is enabled and the visit is not flagged, the visit is automatically approved.

## Auto-Approval

Two levels of auto-approval can be enabled per opportunity:

- **`auto_approve_visits`** — Unflagged visits are automatically set to `approved`
- **`auto_approve_payments`** — `CompletedWork` is automatically approved when all visits are approved (runs via `bulk_approve_completed_work` Celery task)

## Model Relationships

```text
Organization
  ├── CommCareApp
  │     ├── LearnModule
  │     ├── Task
  │     └── DeliverUnit → PaymentUnit
  └── Opportunity (refs learn_app, deliver_app)
        ├── DeliverUnit (its own units of deliver_app)
        ├── PaymentUnit (limits; pay from PaymentUnitRate)
        │     └── PaymentUnit (child, optional)
        ├── OpportunityVerificationFlags (1:1)
        ├── DeliverUnitFlagRules (per DeliverUnit)
        ├── FormJsonValidationRules (per DeliverUnit, M2M)
        ├── PaymentInvoice (refs BilledEntity)
        │     └── Payment (1:1)
        └── OpportunityAccess (per user)
              ├── OpportunityClaim (1:1)
              │     └── OpportunityClaimLimit (per PaymentUnit)
              ├── CompletedModule (per LearnModule)
              ├── AssignedTask (per Task)
              ├── Assessment (per attempt)
              ├── CompletedWork (per entity + PaymentUnit)
              │     └── UserVisit (per form submission)
              └── Payment (per PaymentUnit, for FLW payments)
```

## Key Files

| File                            | Purpose                                                                                               |
| ------------------------------- | ----------------------------------------------------------------------------------------------------- |
| `models/`                       | Models, one module per domain; import them from the package root                                      |
| `api/views.py`                  | Mobile API: claim, progress, delivery                                                                 |
| `views/`                        | Web UI; feature modules `invoices.py`, `worker.py` and `assigned_tasks.py`, the rest in `__init__.py` |
| `tasks.py`                      | Celery tasks: invites, notifications, auto-approval, exports                                          |
| `forms/`                        | Django forms; feature modules `invoices.py` and `assigned_tasks.py`, the rest in `__init__.py`        |
| `tables/`                       | Tables; feature modules `invoices.py`, `worker.py` and `assigned_tasks.py`, the rest in `__init__.py` |
| `export.py`                     | Exports: visits, payments, user status, deliver status                                                |
| `visit_import.py`               | Bulk visit/payment import, exchange rates                                                             |
| `deletion.py`                   | `delete_opportunity()` for stale opportunity cleanup                                                  |
| `utils/completed_work.py`       | `CompletedWorkUpdater`: status calculation and payment accrual                                        |
| `utils/invoice.py`              | Invoice number generation and start date utilities                                                    |
| `../form_receiver/processor.py` | Processes forms from CommCareHQ into modules, assessments, and visits                                 |

`views/`, `forms/` and `tables/` are being split by feature. A feature module such as `invoices.py`, `worker.py` or
`assigned_tasks.py` imports shared helpers from its package's `__init__.py`; the `__init__.py` never imports it back, so
import its names from the submodule itself. The assigned-task modules are named after `models/assigned_tasks.py`, not
`tasks.py`, because `opportunity/tasks.py` holds the Celery tasks.
