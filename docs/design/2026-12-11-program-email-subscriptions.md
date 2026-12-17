# Program email subscriptions

**Date:** 2026-12-11 · **Status:** Draft

## Overview

**Problem:** Connect sends most organization emails to every member of the organization. Many members work on only some of the organization's programs, so they get emails about programs they have nothing to do with. The noise makes it easier to miss the emails that matter.

**Current flow:** when something happens in a program (an opportunity is created or about to end, an invoice is created, reviewed or paid, an audit report is ready), Connect emails the members of the organization involved. Some emails go only to admins, or skip viewers, but nobody can choose which programs they hear about. The daily and monthly reminders bundle every program of the organization into one email.

**Goals:**

- **G1.** Each user chooses, per program, whether they get that program's emails.
- **G2.** Each user chooses whether a program they haven't seen yet starts switched on or off for them.
- **G3.** Nothing changes for anyone on release day: every user stays subscribed to every program.
- **G4.** An email never reaches nobody because a code path forgot to set up subscriptions. Only a user's own choice removes them from an email.
- **G5.** Every program email decides its recipients the same way, in one place.

**Solution in brief:** users get an "Email notifications" page that lists their programs, each with an on/off switch, plus one switch for "Subscribe me to new programs". Connect stores only the choices a user has saved. When it sends a program email, a user's saved choice for that program decides whether they get it. With no saved choice, the program is new to them, and their "new programs" switch decides. Because nothing is stored until a user saves the page, and the "new programs" switch starts on, everyone keeps getting everything until they change it. Emails that bundle several programs are built separately for each user, with only the programs that user is subscribed to.

## At a glance

| Area | Change |
|---|---|
| Django apps | None. The new model lives in the existing `program` app. |
| Data models | A new model, `ProgramEmailSubscription`, holding one user's saved choice for one program. Users gain a `auto_subscribe_program_notifications` switch. See [Data model changes](#data-model-changes). |
| URLs and endpoints | One new page, `/users/email_notifications/`, where a user manages their subscriptions. No API endpoint. |
| Background work | Six existing email tasks filter their recipients. Four of them build their bundle for each user instead of each organization. No new tasks. |
| External services | None |
| Settings and feature flags | None |
| Dependencies | None |
| Templates and frontend | The new Email notifications page, a link to it in the user menu, and a "Manage email notifications" line in the six filtered emails. |
| Developer instructions | A new rule in `AGENTS.md`, added with the implementation, so every new or changed email is checked against this system. See [Developer instructions](#developer-instructions). |

## Product decisions

These were settled while the design was being worked out. The original request said only "an opt-in notification system where the user toggles on the emails they want".

| ID | Question | Why it came up | Decision |
|---|---|---|---|
| P1 | Do users switch emails on and off by email type, by program, or both? | The request didn't say. Filtering by email type alone wouldn't remove the noise from other programs. | By program only. |
| P2 | What happens to existing users when this is released? | True opt-in would stop all program emails for everyone, including invoice and audit emails that need action. | Everyone starts subscribed to every program they can see. |
| P3 | Does a program that appears later start on or off? | The request said opt-in; P2 starts everyone on. | Each user chooses with a "Subscribe me to new programs" switch. It starts on. |
| P4 | Which emails are filtered? | Some emails aren't about a program, or go to an organization that isn't in the program yet. | Filtered: opportunity created, opportunity ending soon, invoices awaiting review, invoice paid, automated invoices created, new audit report. Always sent: program invitations and applications, solicitation invitations, "someone joined your organization", and emails sent to one named person. |
| P5 | Does a subscription bypass an email's existing audience? | Some emails go only to admins or skip viewers. | No. Each email keeps its current audience. Subscriptions can only remove people. |
| P6 | What does a user get from an email that bundles several programs? | Today one email per organization lists every program. | An email listing only the programs they're subscribed to. If none are left, they get no email. |
| P7 | Is the setting per organization? | A program can reach a user through two of their organizations. | No. One page per user, grouped by organization. A program appears once, with one switch. |
| P8 | Does changing "Subscribe me to new programs" affect programs already on the page? | Switching it off could otherwise unsubscribe a user from everything at once. | No. Saving the page keeps the choice for every program shown. The switch only affects programs that appear after that. |
| P9 | Can admins set subscriptions for other users? | Not covered in the request. | No. Users set their own. |
| P10 | How do users find the page? | Not covered in the request. | From the user menu, and from a "Manage email notifications" link in every filtered email. |

## Assumptions

- **A1.** Every opportunity belongs to a program, so every filtered email can tell which program it's about. This holds today: the opportunity's program field can't be empty. If wrong: emails about opportunities with no program would need a rule, most likely "always send".
- **A2.** The programs a user is listed for are those any of their organizations owns, funds, watches, delivers or supervises an opportunity in, or has an accepted program application for. Every filtered email goes to one of these organizations about one of these programs. If wrong: a user could get an email about a program they can't switch off, so the list would need to grow.

## Data model changes

### `program.ProgramEmailSubscription` (new)

**Purpose:** records one user's saved choice for one program (G1). A row exists only after the user saves the Email notifications page. A missing row means the program is new to the user (G2, G3).

| Field | Type | Notes |
|---|---|---|
| `user` | `ForeignKey(User, on_delete=CASCADE)` | |
| `program` | `ForeignKey(Program, on_delete=CASCADE)` | |
| `subscribed` | `BooleanField()` | Whether the user gets this program's emails. |

Unique on `(user, program)`. Extends `BaseModel`, so it records who changed it and when.

### `users.User` (changed)

**Purpose:** holds the user's "Subscribe me to new programs" choice (G2).

| Field | Change | Notes |
|---|---|---|
| `auto_subscribe_program_notifications` | Added, `BooleanField(default=True)` | Decides programs that have no saved choice. Defaults to on so release day changes nothing (G3). |

### Migrations

Schema only. There is no backfill: with no saved choices and the new switch defaulting to on, every user is subscribed to everything (G3).

## Architecture changes

### URLs and endpoints

| Route | View | Purpose | Goals |
|---|---|---|---|
| `/users/email_notifications/` | `EmailNotificationsView` (new, class-based) | Shows and saves the signed-in user's subscriptions. Not scoped to an organization. | G1, G2 |

No API endpoint. ADR-0016 requires API parity for actions taken under an organization; this is a personal setting that isn't scoped to one.

### Behaviour

#### Deciding whether a user is subscribed (G1, G2, G3)

**Entry:** any filtered email, when it works out its recipients.

```mermaid
flowchart TD
    A[User and program] --> B{Saved choice for<br/>this program?}
    B -- yes --> C[Use the saved choice<br/>G1]
    B -- no --> D{Subscribe me to<br/>new programs?}
    D -- on --> E[Subscribed<br/>G2, G3]
    D -- off --> F[Not subscribed<br/>G2]
```

A new module, `program/subscriptions.py`, holds this rule and is the only place that applies it (G5). It offers two functions:

- `subscribed_emails(users, program)`: the email addresses, out of the given users, that are subscribed to one program.
- `subscribed_programs_by_user(users, programs)`: for each of the given users, which of the given programs they're subscribed to. Bundled emails use this.

Both look up the saved choices in one query, not one per user.

Because the rule works from saved choices only, nothing has to happen when an organization gains a program, or when a user joins an organization (G4). That covers a program being created, an organization becoming its funder or a watcher, being given an opportunity to deliver or supervise, and having its application accepted.

#### Sending a program email (G5)

**Entry:** the existing Celery tasks and functions below.

Each email first picks its audience exactly as it does today, then passes it through the subscription rule:

| Email | Where | Audience (unchanged) | Bundled? |
|---|---|---|---|
| Opportunity created | `send_opportunity_created_email` in `program/tasks.py` | All members of the delivering organization | No |
| Opportunity ending soon | `send_opportunity_expiry_reminder_emails` in `program/tasks.py` | All members of the program's owner | Yes |
| Invoices awaiting review | `_send_pm_invoice_review_reminder_email` in `program/tasks.py` | Members of the program's owner, except viewers | Yes |
| Invoice paid | `send_invoice_paid_mail` in `opportunity/tasks.py` | All members of the delivering organization | No |
| Automated invoices created | `_send_auto_invoice_created_notification` in `opportunity/tasks.py` | All members of the delivering organization | Yes |
| New audit report | `send_new_audit_report_notifications` in `audit/tasks.py` | Admins of the program's owner | Yes |

For an unbundled email, the recipient list is the audience minus users not subscribed to the program. If nobody is left, nothing is sent.

For a bundled email, the task groups its items by organization as today. For each organization it then works out each member's subscribed programs and builds that member's email from only those programs' items. A member with no items left gets no email. Members with the same set of items may share one email; that's left to the implementer.

`_get_membership_users_emails` in `program/tasks.py` duplicates `Organization.get_member_emails` (the existing helper that lists an organization's member emails). It's replaced by that helper in a separate `refactor:` commit before this work. Both drop blank addresses, so nobody's emails change.

#### Saving subscriptions (G1, G2)

**Entry:** a signed-in user opens Email notifications from the user menu or from the link in a filtered email.

1. The page lists every program the user can get program emails about (see A2), grouped by organization. Each has a switch showing what the rule above currently decides. A program reached through two organizations appears once, with both organization names.
2. The page also shows the "Subscribe me to new programs" switch.
3. On save, Connect writes a saved choice for every program the page **showed**, on or off, and saves the "new programs" switch, in one transaction. The form carries the list of programs it showed.

Writing a choice for every program shown is what keeps P8: after a save, the "new programs" switch only affects programs that appear later. Using the list the page showed, not the list at save time, means a program that appeared while the page was open still counts as new.

The form ignores any program in the submission that the user isn't listed for.

A new helper, `programs_for_email_subscriptions(user)` in `program/utils.py`, returns the program list. It sits next to `programs_accessible_to_orgs` (the existing helper for programs an organization owns, funds or watches) and adds programs the user's organizations deliver or supervise opportunities in, or have an accepted application for.

### Templates and frontend

**Design:** [Email notifications page mockup](https://claude.ai/artifact/XWxvUBCLSq6tYWR9qFrsfj), built with the Connect Web design system. The switches and the subscription count work, so reviewers can click through it. In outline:

```text
Email Notifications                                 Maternal Health KE · Program Manager   (AW)
───────────────────────────────────────────────────────────────────────────────────────────────
Program Emails
Choose which programs you get emails about, such as new opportunities, invoices and audit reports.

[i] Invitations and emails sent only to you are always delivered, whatever you choose here.

┌──────────────────────────────────────────────────────────────────────────────┐
│ Subscribe me to new programs                                          [on ]  │
│ Programs that appear later start switched on. Never affects those below.     │
└──────────────────────────────────────────────────────────────────────────────┘
┌ Maternal Health KE ─────────────────────────────────────── Program Manager ──┐
│ Newborn Care 2026         Owner                                       [on ]  │
│ Vaccination Outreach      Owner · also via Kisumu Health Network      [on ]  │
│ Nutrition Pilot           Funder                                      [off]  │
└──────────────────────────────────────────────────────────────────────────────┘
┌ Kisumu Health Network ──────────────────────────────────── Network Manager ──┐
│ Malaria Bednet Distribution   Delivering 2 opportunities              [on ]  │
│ Community Screening           Delivering 1 opportunity                [off]  │
│ TB Follow-up        (New)     added since you last saved              [on ]  │
└──────────────────────────────────────────────────────────────────────────────┘
Subscribed to 4 of 6 programs                                           [ Save ]
```

Points the mockup settles:

- Each program row says how the organization is related to it (owner, funder, watcher, delivering), so users can tell programs apart.
- A program reached through two organizations is listed under the first, with a note naming the other (P7).
- A program with no saved choice (new since the user last saved) shows a "New" chip, with its switch set by "Subscribe me to new programs".
- The switches are the codebase's existing toggle style on real checkboxes, so the page is an ordinary Django form that submits on Save.

The page also needs:

- A new Email notifications page: programs grouped by organization, a switch per program, the "new programs" switch, and a Save button. Uses the predefined style classes in `tailwind/tailwind.css`.
- A link to the page in the user menu (`layouts/header.html`).
- A one-line "Manage email notifications" link at the end of the HTML and text versions of the six filtered emails.

### Developer instructions

The implementation PR adds a rule to the Code Style section of `AGENTS.md`, so emails added later don't skip subscriptions. It goes in with the feature, not before, because it points at code this work creates. The rule says that when someone adds an email, or changes who an existing one goes to, they decide whether it's about a program:

- **If it is:** pick its audience as usual, then pass it through `program/subscriptions.py`. An email that lists several programs is built per user from each user's subscribed programs. Add the "Manage email notifications" link, and add the email to the table in [Sending a program email](#sending-a-program-email-g5).
- **If it isn't,** or it goes to an organization not yet in the program: send it to everyone as before, and say why in the PR description.

## Decisions

| Decision | Alternative rejected | Reason |
|---|---|---|
| Store only saved choices, and fall back to the "new programs" switch when there's none. | Create a subscription row for every member whenever an organization gains a program. | That needs hooks in at least six places (program created, funder set, watcher added, opportunity delivered or supervised, application accepted, user joins). Missing one would silently stop emails (G4). |
| Store both on and off choices. | Store only unsubscribes. | Off-by-default for new programs (G2) needs a way to record "on". |
| Saving writes a choice for every program shown. | Write only the programs the user changed. | Otherwise switching "new programs" off would also unsubscribe the user from every program they never touched (P8). |
| Put the model in the `program` app. | The `users` app. | It's a relation to programs, and the program list and filter live there. |
| One setting per user, not per organization membership. | One per membership. | A program can reach a user through two organizations, and one switch per program is simpler to understand (P7). |

## Risks

- **A filtered email is missed, so some users keep getting noise.** The [Sending a program email](#sending-a-program-email-g5) table lists every email that currently goes to a whole organization about a program. Tests cover each one.
- **A new program email is added later without the filter.** The implementation adds a rule to `AGENTS.md` (the instructions developers and coding agents follow in this repo); see [Developer instructions](#developer-instructions).
- **A bundled reminder now sends one email per user instead of one per organization.** For large organizations that's more outgoing mail. Users with the same items can share an email, and the volume is still bounded by the number of members.
- **A user unsubscribes from everything and misses an email that needs action**, such as invoices awaiting review. This is their choice (P5, P9). The "Manage email notifications" link and the page itself show what they're subscribed to.
- **The program list misses a relationship**, so a user gets emails about a program they can't switch off. A2 checks the list against every filtered email. A test asserts that each filtered email's program appears in its recipients' lists.

## Optimization opportunities (optional)

- Personal emails (org invite, reviewer assignment, application updates) and the Delivery Stats export could also get a "manage" link or an off switch. Left out because they go to one named person and aren't program noise.
- Per-email-type switches could sit on the same page later, using the same rule. Left out by P1.
