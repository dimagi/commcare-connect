# Inaccessibility review for reassigned work areas

Jira: CCCT-2960 (part of CCCT-2931). Ticket 5 of the reassignment spec (CCCT-2748,
[PR #1590](https://github.com/dimagi/commcare-connect/pull/1590)).

Depends on: CCCT-2956 (every worker's visits count towards an area's status, done) and CCCT-2958
(shared reassignment checks, in QA).

This spec goes beyond the parent spec, which said the reassignment work adds no routes. It adds
an API for reviewing inaccessibility requests, because ADR-0016 requires one once the review
changes.

## Overview

**Problem.** A worker can ask for a work area to be marked inaccessible. The area then waits for
a manager to approve or deny the request. Since CCCT-2958, a manager can reassign such an area
before reviewing the inaccessibility request, for example to see whether someone else can reach
it. The inaccessibility review was built for an area that still has the worker who asked, and two things go wrong once the
area has moved:

- Denying resets the area to "not visited". Visits the new worker made while the request was
  open stop showing in the area's status, even though they are recorded.
- The review panel shows only the worker who made the request. The manager can't see that the
  area now belongs to someone else, or that someone has been working in it.

**Current flow.**

1. A worker submits an inaccessibility form for a "not visited" area. The area becomes "request
   for inaccessible" and appears in the map's Inaccessible Mode list.
2. A manager may reassign the area. The request stays open and the area keeps its status.
3. The new worker's visits are recorded against the area but don't change its status while the
   request is open. The new worker can't raise a request of their own.
4. The manager opens the request on the map, sees the requester, reason and photo, and approves
   or denies it.
5. Approving makes the area "inaccessible". It stays with whoever holds it.
6. Denying makes the area "not visited" and sends the requester a push notification, "Your
   request to mark a work area inaccessible has been declined."

**Goals.**

- **G1.** Approving a request on a reassigned area makes it "inaccessible" and leaves it with
  its current worker.
- **G2.** Denying a request sets the area's status from its visits, instead of always "not
  visited".
- **G3.** The worker who made the request is notified of the outcome, approved or denied, even
  if the area has moved. When the area has moved, the worker who now holds it is notified too.
- **G4.** The review panel shows "Currently assigned to <name>" when the area's worker isn't the
  one who made the request.
- **G5.** After a denial, the map shows the area's new status and marks it as denied, whatever
  that status is.
- **G6.** Everything a reviewer can see and do in the review panel is also possible through the
  data API, with the same rules (ADR-0016).
- **G7.** The review panel shows how many visits Connect received for the area since the request
  arrived, so the reviewer can see evidence that the area can be reached before approving.

**Solution in brief.** Some of this is already true of today's code: approving leaves the
worker alone, and the denial notification already goes to the requester. Those get tests so
they stay that way. Approving now notifies the requester too, and on a reassigned area either
outcome also notifies the worker who now holds it.
Denying changes so the area's status is worked out from its visits, using
the same rule as when a visit arrives, starting from "not visited". The review panel adds a line
for the current worker when it differs from the requester, and a count of the visits received
since the request arrived, taken from the area's existing change history. The map stops treating "not visited"
as the sign of a denial and is told explicitly instead. Reviewing requests has no API today, and
ADR-0016 says a gap like that is closed the next time its UI action changes. So the review logic
moves out of the map's view into one function that the map and new API endpoints both call, and
that move comes first so the behaviour change reaches both at once. The same move starts a work
area status service: one function that decides an area's next status for the review and for
incoming visits. Other status changes move onto it in follow-up tickets.

## At a glance

| Area | Change |
|---|---|
| Django apps | None |
| Data models | None. The time a request arrived comes from the work area's existing change history (see [Visits since the request](#visits-since-the-request-g7)). |
| URLs and endpoints | Beyond the parent spec, which added no routes: two new data API endpoints: list inaccessibility requests, and approve or deny one. The attachment API can also serve request photos. On the map, the review panel shows the current worker, and the approve/deny action recalculates status on denial and says in its response whether the request was denied. See [URLs and endpoints](#urls-and-endpoints). |
| Background work | One new Celery task in `microplanning/tasks.py` for the review notifications, built on the helper the work area assignment notifications use, so tapping one syncs the app. It replaces the generic push task the denial uses today. |
| External services | None new. A denial already updates the area's CommCare HQ case; it now sends the recalculated status. |
| Settings and feature flags | None. Stays behind the existing microplanning feature flag. |
| Dependencies | None |
| Templates and frontend | Two lines added to the review panel (the current worker and the visits since the request), and the map reads the denial from the response. See [Templates and frontend](#templates-and-frontend). |
| Code structure | New `microplanning/work_area_status.py`, which decides a work area's next status. Review and visit recalculation use it; other status changes move onto it later. See [Work area status service](#work-area-status-service). |
| App READMEs | `form_receiver/README.md` lists when an area's status is recalculated; a denial is added. |

## Product decisions

User-facing choices this spec makes where the ticket didn't settle them.

| ID | Decision | Why |
|---|---|---|
| P1 | When a request on a reassigned area is approved, the area stays with its current worker, not the worker who raised the request. | The ticket asked "new or original?". The reviewer's organization moved the area on purpose, and moving it back would put it on the requester's phone again. Once inaccessible, the area can't be reassigned. |
| P2 | Both outcomes send a notification. The worker who raised the request is told whether it was approved or denied. When the area has moved, the worker who now holds it is told too, with wording that doesn't say they made the request: "One of your work areas has been marked inaccessible." on approval and "A request to mark one of your work areas inaccessible has been declined." on denial. When the two are the same worker, only the requester's notification is sent. | A denial doesn't show on the phone as a refusal: the area just goes back to "not visited" or "visited", and a requester who no longer holds the area doesn't see it at all. An approval does show, as "inaccessible", but only after the current worker's next sync, and a requester who no longer holds the area never sees it. The current worker can see that a request is open, because a reassigned area's HQ case reaches their phone with `wa_status` set to "request for inaccessible", though without the reason or photo. Without a message, a review would change their area's status with no explanation, and after an approval they might keep visiting until their phone syncs; tapping the notification syncs it. Notifying on both outcomes gives one rule, which is simpler to explain and test. |
| P3 | Every denial works out the area's status from its visits, not only denials on reassigned areas. A denied area can now show "visited" or "expected visit count reached", where today it always shows "not visited". | An area that was never moved can also have visits. Forms arrive late and out of order, so a visit the requester made before asking can reach Connect afterwards, and visits made while the request waits are recorded without changing the status. Resetting those areas to "not visited" would leave their status wrong until the next visit arrives. A denied area that lands on "visited" can't get a new request, be unassigned or be excluded, since those need "not visited". That is intended: a visit shows the area can be reached. |
| P4 | The review panel shows "N visits recorded since the request" when the area has visits Connect received after the request arrived. Approval is still allowed. Decided with the delivery team. | A worker visiting the area after the request is evidence that it can be reached, and approving hides that. Reviewers (admins of the network manager, supervising, program manager or funder organization) should see it without leaving the panel. Showing nothing and leaving the reviewer to check the visits page was rejected, because reviewers wouldn't know to look. Blocking approval while such visits exist was rejected, because a visit doesn't prove the whole area can be reached, and the reviewer is better placed to judge. |

## Assumptions

- **A1.** An area waiting on a review always has a worker. Unassigning only works on "not
  visited" areas, on the map and through the data API, so the area can't lose its worker while
  the request is open. If this changes, a denied area with no worker would keep "not visited",
  which is fine.

## Architecture changes

### URLs and endpoints

| Route | View | Change | Goals |
|---|---|---|---|
| `/a/<org_slug>/microplanning/<opp_id>/review_inaccessibility/<work_area_id>/` | `review_inaccessibility_request`, which renders the review panel | Passes the area's current worker to the panel when it isn't the requester, and the number of visits received since the request. | G4, G7 |
| `.../review_inaccessibility/<work_area_id>/action/` | `act_on_inaccessibility_request`, the approve/deny action | Calls the new shared review function. Denying recalculates status. The response's `inaccessibilityReviewed` event, which the map listens for, gains `denied: true/false`. | G1, G2, G3, G5 |
| `/export/opportunity/<opp_id>/inaccessibility_requests/` (new, GET) | New list view in the data API | The opportunity's inaccessibility requests, with their status. See [Reviewing through the API](#reviewing-through-the-api-g6). | G6 |
| `/export/opportunity/<opp_id>/inaccessibility_requests/<request_id>/review/` (new, POST) | New review view in the data API | Approves or denies one pending request. | G6 |
| `/export/opportunity/<opp_id>/attachment/` and `.../attachment_signed_url/` | The data API's attachment download | Also serves photos attached to inaccessibility requests. Today it only accepts a file that belongs to a visit in the opportunity; it will also accept one that belongs to an inaccessibility request on one of the opportunity's work areas, as the map's own download already does. | G6 |

Permissions don't change on the map, where reviewing needs admin access to the opportunity: an
admin of the network manager, supervising, program manager or funder organization. The new
endpoints admit the same organization admins, plus the microplanning feature flag. Like every
data API endpoint, they find the opportunity through the caller's organization memberships
(`accessible_opportunities`), so Dimagi staff whose `ALL_ORG_ACCESS` permission lets them review
on the map without a membership are not admitted. That is the data API's existing rule, and
ADR-0016's parity covers organization members, not staff-only access.

- **List:** the `export` token scope, plus the admin check and the flag. The data API's existing
  read endpoints have neither the admin check nor the flag, so ticket 0 adds a base for
  admin-only reads.
- **Review:** the `write` token scope, the admin check and the flag, like the work area bulk
  update.
- **Photos:** the attachment API keeps its own rule: the `export` scope and view access to the
  opportunity, with no flag. Anyone who can view the opportunity can therefore download a
  request photo if they have its id, as on the map today, where the photo download needs only
  view access.

### Work area status service

Today each caller sets a work area's status itself, in seven places across four modules:
assigning (`microplanning/services.py`), unassigning on the map (`microplanning/helpers.py`) and
through the API (inside `data_export/serializer.py`), excluding (`microplanning/helpers.py`),
raising a request (`form_receiver/processor.py`), reviewing one (the map's view) and
recalculating from visits (`WorkArea.recalculated_status()`). The rules for which changes are
allowed are spread the same way, so no one place says what an area can move to.

This work adds `microplanning/work_area_status.py` with one function that decides the next
status:

```python
class WorkAreaEvent(TextChoices):
    VISIT_RECORDED = ...
    REQUEST_APPROVED = ...
    REQUEST_DENIED = ...


def next_status(work_area, event) -> WorkAreaStatus:
    """Raises InvalidWorkAreaTransition if the event isn't allowed from the area's status."""
```

| Event | Allowed from | Next status |
|---|---|---|
| `REQUEST_APPROVED` | "request for inaccessible" | "inaccessible" |
| `REQUEST_DENIED` | "request for inaccessible" | Worked out from the area's visits, starting from "not visited" (G2, P3) |
| `VISIT_RECORDED` | Any status | Today's rule from `recalculated_status()`, unchanged: areas that aren't "not visited", "visited" or "expected visit count reached", or have no worker, keep their status |

- `WorkArea.recalculated_status()` and `update_status()` call `next_status(self, VISIT_RECORDED)`
  and keep their names, so the form receiver and visit approval don't change.
- The shared review function gets the new status from `next_status` instead of the map view's
  `_ACTION_TO_NEW_STATUS` table, which is removed.
- The service decides; callers save. Saving differs by caller: a review records the reviewer in
  the change history and a visit records the area's worker, and only some callers update the HQ
  case. So saving, history and HQ stay where they are.

The other status changes (assigning, unassigning, excluding, raising a request) move onto the
service in follow-up tickets; see [Follow-up tickets](#follow-up-tickets). Until then, three
events go through the service and those four don't.

### Behaviour

#### Approving a request (G1, G3)

**Entry:** a reviewer clicks "Approve as Inaccessible" in the review panel, or approves through
the API.

The area becomes "inaccessible", the request is marked approved, the group's centre point is
recalculated without the area, and the area's HQ case is updated, as today. The area's worker
isn't touched, so it stays with whoever holds it (P1). Visits recorded while the request was
open stay as they are; their review and payment are unaffected.

New: after commit, the requester gets an "Inaccessibility Request Approved" notification, "Your request to mark a work area inaccessible has been approved." When the area's current worker is someone else,
they also get one, "One of your work areas has been marked inaccessible." When the two are the same worker, only the requester's
notification is sent (P2). See [Review notifications](#review-notifications) for how they are
sent.

Add a test that approves a request on an area held by a different worker than the requester,
and checks the worker is unchanged.

#### Denying a request (G2, G3, G5)

**Entry:** a reviewer clicks "Deny Request" in the review panel, or denies through the API.

```mermaid
flowchart TD
    A[Reviewer denies request] --> B[Lock area, check request is still pending]
    B --> C[Start from 'not visited']
    C --> D{Any visits on the area,<br/>from any worker?}
    D -- No --> E[Not visited]
    D -- Yes --> F{Approved visits reach<br/>the expected count?}
    F -- No --> G[Visited]
    F -- Yes --> H[Expected visit count reached]
    E & G & H --> I[Save status, mark request denied,<br/>update HQ case - G2]
    I --> J[After commit: notify the requester,<br/>and the current worker if different - G3]
    I --> K[Response tells the map 'denied' - G5]
```

The review locks the area, and so does the form receiver, so a visit form arriving at the same
moment waits for the review to finish and then recalculates from the saved status. Approving
visits on the visits page doesn't lock the area today: it loads the area early and recalculates
at the end of the request. If a denial commits in between, the approval still sees "request for
inaccessible" and changes nothing, so an area whose approved visits just reached the target stays
"visited". Workers usually stop visiting an area once it reaches its target, so no later
recalculation may come to fix it. Ticket 1 therefore makes visit approval lock each affected
area (in id order, so two approvals can't deadlock) and re-read it before recalculating.
Whichever of the denial and the approval runs second then sees what the first one did.

Editing an area's expected visit count on the map (`ModifyWorkAreaUpdateView`) has the same
race: it loads the area without a lock, so if a denial commits first, the edit recalculates
from the stale "request for inaccessible" and changes nothing, and an area the new target makes
"reached" stays "visited". Its HQ case update also sends that stale status to HQ, overwriting
the denial's. Ticket 1 makes the edit lock and re-read the area before saving, recalculating and
updating HQ. The data API's bulk update already works on locked, re-read areas.

1. The area's status comes from `next_status(area, REQUEST_DENIED)`: it is set to "not
   visited", then recalculated from its visits with the same rule used when a visit arrives (since CCCT-2956: every worker's visits count, rejected ones
   included). This applies
   to every denial, whether or not the area was reassigned (P3). The
   recalculation can't simply run on the area as it is: it leaves areas in "request for
   inaccessible" untouched, so it has to start from "not visited".
2. The status change is saved in the area's change history under the reviewer's name, as today.
   The save the form receiver uses after a visit records the area's worker instead, so the
   denial reuses only the calculation, not that save.
3. The area's HQ case gets the recalculated status. If HQ fails, nothing is saved and
   the reviewer sees the existing "Failed to sync" error.
4. After commit, the requester gets the existing "Inaccessibility Request Denied"
   notification (P2), with its wording unchanged. The code already sends it to the worker on
   the request. When the area's current worker is someone else, they also get a notification,
   worded for someone who didn't make the request: "A request to mark one of your work areas inaccessible has been
   declined." When the two are the same worker, only the requester's notification is sent.
5. The response tells the map the new status and that the request was denied (see
   [Templates and frontend](#templates-and-frontend)).

After the denial, the current worker can raise a new request only if the area is "not visited".
That rule lives in the form receiver and doesn't change.

#### Review notifications

Both outcomes notify through one new task in `microplanning/tasks.py`,
`send_inaccessibility_review_notification(opportunity_access_id, outcome, to_requester)`, which
picks the title and wording from the table below. It sends through `_push_to_worker`, the helper
the work area assignment and reassignment notifications use, so tapping the notification opens
the app home screen, which syncs it. That matters most after an approval: until the current
worker's phone syncs, it still shows the area as "request for inaccessible" and they may keep
visiting it. The denial today goes through the generic `send_push_notification_task`, which
doesn't sync on tap, so it moves to the new task with its wording unchanged.

The shared review function dispatches it with `delay_on_commit`: once to the requester, and once
to the current worker when the area has moved.

| Outcome | To | Title | Body |
|---|---|---|---|
| Approved | Requester | Inaccessibility Request Approved | Your request to mark a work area inaccessible has been approved. |
| Approved | Current worker, if different | Work Area Marked Inaccessible | One of your work areas has been marked inaccessible. |
| Denied | Requester | Inaccessibility Request Denied | Your request to mark a work area inaccessible has been declined. (unchanged) |
| Denied | Current worker, if different | Inaccessibility Request Denied | A request to mark one of your work areas inaccessible has been declined. |

#### Showing the current worker (G4)

**Entry:** a reviewer opens a pending request from the Inaccessible Mode list.

The panel keeps the "Frontline Worker" row for the requester. When the area's worker isn't the
requester, a line below it reads "Currently assigned to <name>". Nothing extra shows when they
are the same. The Inaccessible Mode list on the map keeps showing only the requester.

#### Visits since the request (G7)

**Entry:** a reviewer opens a pending request from the Inaccessible Mode list, or lists requests
through the API.

When the area has visits Connect received after the request arrived, the panel shows "N visits
recorded since the request" (P4). Nothing extra shows when there are none. Approving and denying
are unchanged.

Requests only store the date of visit from the worker's phone, so visits on the same day can't
be placed before or after it. The time the request arrived comes instead from the work area's
change history (django-pghistory, which tracks `WorkArea.status`), which already records the
moment Connect saved the area as "request for inaccessible". The history also gets a row when
other tracked fields change, such as `opportunity_access` on a reassignment, and that row still
shows "request for inaccessible". So the latest such row isn't the arrival time. The arrival time
is the first row that moved into "request for inaccessible": the earliest such row after the
latest row with any other status. An area has at most one pending request, so that row belongs to
it.

The count is the area's visits, from any worker, whose `date_created` (when Connect received
them) is after that time. A visit received before a reassignment still counts. Status has been
tracked since before inaccessibility requests existed, so every request, including those already
pending at release, has an arrival time; no migration is needed. A visit the requester made
before asking but that reached Connect late is still counted; that is rare and accepted.

The count is worked out by one function in `microplanning/helpers.py`, which the panel and the
API list both call.

#### Reviewing through the API (G6)

**Entry:** an API client of a reviewer's organization lists requests or reviews one.

Following ADR-0015, two shared pieces sit in the microplanning app, and both the map and the API
start from them:

- **`decide_inaccessibility_request(user, opportunity, request_id, action)`**, a new service in
  `microplanning/services.py`. It:
  - checks the user has admin access to the opportunity, by the same organization rule the map
    and the API use;
  - locks the request's work area and checks the request is still pending and the area still
    "request for inaccessible";
  - gets the new status from `next_status`, saves it, marks the request, updates the HQ case
    and queues the approval or denial notifications after commit (to the requester, and to the
    current worker if different);
  - returns the area's new status and whether the request was denied.

  It raises a new error, `InaccessibilityRequestNotPending`, when the request has already been
  reviewed, and lets the existing HQ error through when HQ fails. The map's view looks up the
  pending request for its work area and calls the service. Each caller turns the errors into its
  own responses: the map keeps its 409 and 500, the API returns 409 and 502.
- **`inaccessibility_requests_visible_to(user, opportunity)`**, a new function in
  `microplanning/helpers.py` returning the requests a user may see: all of the opportunity's
  requests for an admin, none otherwise. The map's pending list and the API list both start from
  it.

Approving and denying through the API therefore behave exactly as described above.

**Listing requests** returns the opportunity's requests in id order, keyset-paged like the other
version 2 data API lists. An optional `status` parameter filters by status, for example
`?status=PENDING` for the requests waiting on review. Each request has:

| Field | Notes |
|---|---|
| `id` | The request. Used in the review URL. |
| `work_area_id`, `work_area_slug` | The area the request is for. |
| `status` | `PENDING`, `APPROVED` or `DENIED`. |
| `requested_by_username` | The worker who raised it. Workers are identified by username, as in the work areas endpoint. |
| `assigned_username` | The area's current worker (G4). Added with the panel change (ticket 2). |
| `date_of_visit`, `reason`, `additional_details` | As shown in the panel. |
| `photo_blob_id` | For downloading the photo through the attachment API. Blank if no photo arrived. |
| `visits_since_request` | The number of visits received since the request arrived (G7). Blank for requests that are no longer pending, because the arrival time is found only for the area's pending request. Added with the panel change (ticket 2). |

**Reviewing a request** takes `{"action": "approve"}` or `{"action": "deny"}` and returns the
area's new status and whether the request was denied. Errors:

- 400 for an action other than approve or deny.
- 403 for a token without the `write` scope.
- 404 for a request outside the opportunity, a caller without admin access, or the flag off.
- 409 when the request is no longer pending, the same case the panel reports as "Please reload the
  page and try again".
- 502 when CommCare HQ fails, with nothing saved, as the work area bulk update does.

### Templates and frontend

- **Review panel** (`templates/microplanning/review_inaccessibility_panel.html`): the "Currently
  assigned to <name>" line (G4), and the "N visits recorded since the request" line (G7).
- **Map** (`templates/microplanning/map_handler.html`): when a review is saved, the map
  currently assumes a denial if the new status is "not visited". It uses that to colour the area
  as denied in Inaccessible Mode and to remember it as denied when the map reloads. A denial can
  now leave the area "visited" or "reached", so the map reads the new `denied` value from the
  response instead (G5).
- **Denied areas on reload**: the list of denied areas the map loads with already includes
  "visited" and "reached" areas, because it only leaves out areas that are waiting on a review or
  inaccessible. Only its description, which says a denial returns the area to "not visited",
  needs correcting.

## Decisions

| Decision | Alternative rejected | Reason |
|---|---|---|
| One function decides a work area's next status; callers save it. | Each caller sets the status itself. | Status rules are spread over seven places in four modules. Saving stays with the caller because the change history and HQ updates differ by caller. |
| On denial, start from "not visited" and run the existing recalculation. | Write a separate status rule for denials. | One rule for status means denial and incoming visits always agree. |
| Restore "not visited" first, then recalculate. | Let the recalculation handle "request for inaccessible" itself. | Visits arriving while a request is open must keep not changing status. Changing the recalculation would change that too. |
| Send `denied` explicitly in the review response. | Keep inferring a denial from the status. | The status no longer tells you whether the request was denied. |
| Add the review API in this work, before the denial change. | Leave the API for later. | ADR-0016: a gap is closed the next time its UI action changes, and follow-up tickets slip. Doing it first means the denial change reaches both the map and the API at once. |
| One shared review function that both the map and the API call. | Separate logic in each view. | ADR-0015, and copied rules drift apart. |
| Visit approval and the map's expected visit count edit lock and re-read each area before recalculating. | Accept the race with denial. | Without the lock, an area that reaches its target during a denial can stay "visited" for good, since workers stop visiting reached areas. |
| Review a request by its own id in the API. | By work area id, as the map does. | An area can have many requests over time; the list returns request ids, so clients don't need to look up the area. |

## Risks

- **Approving can hide that an area was reachable.** If the new worker visited the area, it
  still becomes "inaccessible" on approval. The panel shows the visits received since the
  request (P4), but doesn't block approval, so a reviewer who overlooks the count can still
  approve.
- **Denied areas show a status other than "not visited".** Anyone reading the map or the
  coverage numbers who expects denial to mean "not visited" may be surprised. The denial is
  still visible: the map's Inaccessible Mode, where reviewers work through requests, colours
  areas from their requests rather than their status, so a denied area stays light red
  ("Denied") whatever its status is. Ticket 1 keeps this working by having the map read the
  denial from the review response instead of the status.
- **A rejected visit also locks the area.** Status counts every visit, rejected ones included,
  so a visit rejected because the worker wasn't really there (for example fake GPS) still makes
  a denied area "visited", with no way back to a request. This already happens today to any
  area whose only visit was rejected; this work applies the same rule to denials. Changing it
  means changing how status counts visits everywhere, which is out of scope.

## Tests

Test the shared service and the visibility function directly; keep the view and API tests to
checking how each one turns results and errors into responses.

- `next_status` gives the expected status for each event from each starting status, and raises
  `InvalidWorkAreaTransition` for an approval or denial on an area that isn't "request for
  inaccessible".
- Approving a request on a reassigned area leaves its current worker and makes it "inaccessible".
- Denying with no visits gives "not visited"; with unapproved visits gives "visited"; with
  enough approved visits from the previous and new worker together gives "expected visit count
  reached".
- Approving or denying a request on an area that hasn't moved sends one notification, to the
  requester. On a reassigned area, the requester gets the requester's notification and the
  current worker gets the current worker's, for both outcomes.
- The denial's change-history entry names the reviewer, not the area's worker.
- The HQ case update on denial carries the recalculated status.
- The panel shows "Currently assigned to" only when the current worker differs from the
  requester.
- The visit count includes only visits received after the request arrived, for a request raised
  before release too, and still counts a visit received before the area was reassigned while
  its request was open.
- The action response says `denied: true` on denial and `false` on approval.
- The API lists requests with the fields above, filters by `status`, and only for callers with
  admin access and only with the microplanning flag on.
- Approving and denying through the API give the same results as the map, including 409 for a
  request that isn't pending and 502 with nothing saved when HQ fails.
- The attachment API serves a request's photo to a caller with access, and nothing for a request
  in another opportunity.

## Jira tickets

| # | Ticket | Goals | Depends on |
|---|---|---|---|
| 0 | Work area status service, shared review function and inaccessibility review API | G1, G6 | — |
| 1 | Recalculate a work area's status when an inaccessibility request is denied, and notify workers of every review outcome | G2, G3, G5 | 0, CCCT-2956 (done) |
| 2 | Show the current worker and recent visits in the review panel and the API | G4, G7 | 0 |

Tickets 1 and 2 touch different code and can be built in parallel once ticket 0 is merged.
None of them needs CCCT-2958 to be merged: the tests can give an area a different worker
directly. The reassigned case can only happen in real use once CCCT-2958 is released.

**0. Status service, shared review function and API.** No change in behaviour.
- Add `microplanning/work_area_status.py` with `next_status` for the review and visit events,
  giving today's results (a denial gives "not visited"). `WorkArea.recalculated_status()` and
  `update_status()` call it.
- Move approving and denying out of the map's view into `decide_inaccessibility_request`, with
  the new not-pending error; it gets the new status from `next_status`. The map's view calls it
  and keeps its responses.
- Add `inaccessibility_requests_visible_to` and start the map's pending list from it.
- Add the list and review endpoints with the permissions under
  [URLs and endpoints](#urls-and-endpoints), including a base for admin-only reads.
- Let the attachment API serve inaccessibility request photos.
- Tests: `next_status` for each event and starting status; service and visibility tests with
  today's denial behaviour; approving a request on a
  reassigned area leaves its current worker in place (P1, G1); the API tests listed under
  [Tests](#tests).

**1. Recalculate status on denial, and notify workers of the outcome.**
- In `next_status`, a denial sets the area to "not visited" and recalculates its status from
  its visits (P3). The map and the API both get this through the shared review function.
- The review response says whether the request was denied, and the map uses that instead of
  checking for "not visited". These two changes ship together, or the map shows denied areas
  wrongly.
- Add `send_inaccessibility_review_notification` (see
  [Review notifications](#review-notifications)) and send both outcomes through it, so tapping
  one syncs the app. Approving now notifies the requester, and on a reassigned area both
  outcomes also notify the current worker (P2).
- Correct the description of the denied-areas list, and add denial to the list of status
  recalculations in `form_receiver/README.md`.
- The map's script is inline in `map_handler.html`, which AGENTS.md discourages. Ask the
  reviewer whether to move the review handler into `static/js` in a separate `refactor:` commit.
- Visit approval on the visits page locks each affected area, in id order, and re-reads it
  before recalculating its status. The map's expected visit count edit locks and re-reads its
  area before saving, recalculating and updating HQ (see the locking note under "Denying a
  request").
- Once the release has fully deployed and no old code is serving denials, check production for
  denied areas that have visits but still show "not visited" (denied before this change). If
  any exist, recalculate them the same way a denial does, including the HQ case update, keeping
  the old status if HQ fails. Running it before release would miss areas denied by the old code
  between the check and the deploy.
- Tests: visit approval and the expected visit count edit recalculate from the area's saved
  status, not the one they loaded earlier; denial with no visits, with unapproved visits, and with approved visits from two
  workers reaching the target; the HQ case update carries the new status; the requester is notified
  of an approval or a denial, and on a reassigned area the current worker gets their own
  notification (P2); the response says `denied` true or false; an API denial gives the
  same status.

**2. Review panel changes.** Both parts change the same panel, so they are one ticket.
- The panel shows "Currently assigned to <name>" below the requester when the two differ, and
  the API list gains `assigned_username`.
- The panel shows "N visits recorded since the request" (P4), and the API list gains
  `visits_since_request`. The request's arrival time comes from the work area's change history
  (see [Visits since the request](#visits-since-the-request-g7)); no migration.
- Tests: the current-worker line shows only when the workers differ; the visit count, including
  for a request raised before release and for an area reassigned while its request was open,
  where a visit received before the reassignment is still counted; the API gives a blank count
  for requests that aren't pending.

### Follow-up tickets

Not part of CCCT-2960. Each moves more status changes onto the work area status service, adding
its event to `next_status` and its tests.

- **Assigning and unassigning**: `prepare_work_area_assignments` in `microplanning/services.py`,
  unassigning on the map in `microplanning/helpers.py`, and unassigning through the API, which
  also takes the status change out of `data_export/serializer.py`.
- **Excluding**: `microplanning/helpers.py`.
- **Raising an inaccessibility request**: `process_work_area_update` in
  `form_receiver/processor.py`, whose "only from not visited" rule becomes the event's allowed
  status. Form ingest is a core flow (`docs/core-flows.md`), so this gets its own ticket.

Once all three have landed, `WorkArea.NOT_REASSIGNABLE_STATUSES` and the form receiver's guard
can be expressed through the service too.

### Future work

Not part of CCCT-2960 and not yet ticketed.

- **Inaccessibility history of a work area**: a UI element where a reviewer can see every
  inaccessibility request made on an area, not only the pending one: who raised each, the reason
  and photo, and whether it was approved or denied. Once areas can be reassigned and denied
  areas can get new requests, an area can collect several requests from different workers, and
  today the map only shows the pending one. `WorkAreaInaccessibilityRequest` keeps every request
  and its outcome, but not who reviewed it or when, so showing that needs the model to record it
  or to be tracked in the change history. Under ADR-0016 the same history must also be readable
  through the data API; the list endpoint this spec adds may cover it once it can filter by work
  area. Recording when each request arrived would also let the API give `visits_since_request`
  for past requests, which this spec leaves blank.
