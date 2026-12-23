# Behaviour stories

Behaviour stories gathered from PRs merged to `main`. Each story is one small behaviour that the PR, its ticket or a linked spec says is intended. Behaviour that only the code shows is not recorded.

Rules for this file:

- Append only. Never edit or delete an existing story. To change behaviour, add a new story and list the old one under its "Supersedes". A story for an older PR whose behaviour a story already in the file has since changed is marked "Superseded by" that story when it is written.
- Stories are grouped by PR, with a horizontal line after each group. Each group links to its PR's entry under "Sources" at the bottom of the file, and each sources entry links back to its stories or says there are none.
- Every run adds a row to the runs table, including runs that found no merged PRs.
- Each run covers two windows. Forward: PRs merged after the newest "Covered up to" time. Backward: PRs merged in the 2 weeks before the oldest "Covered from" time, stopping at 2026-01-01.
- Stories are in the order runs found them, not in merge order.

## Runs

| Run date   | Covered from (UTC)  | Covered up to (UTC) | PRs checked                                                                                                                                                                                                                                                                                                                                                                                                                                                                                | Stories added | Notes                                                                                                                                                                                                                                                                                                                    |
| ---------- | ------------------- | ------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| 2026-12-17 | 2026-12-16 12:29:27 | 2026-12-16 13:49:20 | #1943, #1944, #1945                                                                                                                                                                                                                                                                                                                                                                                                                                                                        | 14            | Trial run: the last 3 merged PRs only.                                                                                                                                                                                                                                                                                   |
| 2026-12-17 | 2026-12-02 12:29:27 | 2026-12-17 13:14:00 | #1942, #1934, #1941, #1939, #1812, #1933, #1897, #1902, #1716, #1899, #1888, #1914, #1877, #1912, #1661, #1910, #1908, #1895, #1891, #1871, #1906, #1898, #1872, #1905, #1858, #1861, #1860, #1859, #1862, #1866, #1892, #1893, #1842, #1903, #1901, #1894, #1884, #1896, #1849, #1890, #1869, #1810, #1745, #1887, #1875, #1886, #1881, #1885, #1721, #1880, #1874                                                                                                                        | 232           | Run by hand. Backward window: 2 weeks.                                                                                                                                                                                                                                                                                   |
| 2026-12-23 | 2026-11-18 12:29:27 | 2026-12-17 13:14:00 | #1736, #1715, #1867, #1868, #1831, #1777, #1824, #1748, #1803, #1854, #1779, #1852, #1807, #1847, #1826, #1768, #1850, #1837, #1838, #1840, #1841, #1844, #1801, #1687, #1836, #1843, #1835, #1845, #1834, #1793, #1795, #1794, #1789, #1788, #1791, #1804, #1734, #1833, #1649, #1832, #1830, #1747, #1822, #1778, #1829, #1827, #1825, #1823, #1813, #1814, #1809, #1798, #1786, #1808, #1771, #1805, #1806, #1770, #1799, #1760, #1784, #1785, #1782, #1783, #1781, #1780, #1773, #1769 | 274           | Scheduled run. Forward window: no PRs merged. Backward window: 2 weeks. Not reached: Google Docs and Sheets linked from tickets (CCCT-3014, CCCT-2908, CCCT-2972, CCCT-2892, CCCT-2741, CCCT-2616, CCCT-2249, CI-1060), Sentry issues, a Slack thread and a Loom video.                                                  |
| 2026-12-23 | 2026-11-04 12:29:27 | 2026-12-17 13:14:00 | #1776, #1766, #1743, #1744, #1750, #1765, #1764, #1763, #1762, #1761, #1708, #1755, #1756, #1746, #1757, #1758, #1759, #1723, #1754, #1749, #1665, #1739, #1752, #1673, #1733, #1711, #1628, #1725, #1732, #1664, #1731, #1705, #1729, #1728, #1730, #1727, #1724, #1722, #1720, #1718, #1654, #1714, #1682, #1707, #1702, #1701, #1685, #1703, #1700, #1645, #1696, #1693, #1694, #1695, #1692, #1662, #1608, #1681, #1679, #1642, #1622, #1613, #1680, #1672, #1512, #1670, #1676, #1674 | 187           | Scheduled run, the second on this date. Forward window: no PRs merged. Backward window: 2 weeks. Not read: Google Docs and Sheets linked from tickets (CCCT-2249, CCCT-2631, CCCT-2768, CCCT-2850, CCCT-2954, CI-1008, CI-1014), Sentry issues, the CCCT-2897 mockup, Figma designs, a Claude artifact and a Loom video. |

## Stories

### Stories from PR 1943

[Sources](#pr-1943)

- **BS-0001.** Given a user is an admin of an organization that manages an opportunity's program, when they send `GET /api/opportunities/<opportunity_id>/microplanning/`, they get `{"enabled": true}` or `{"enabled": false}` for that opportunity.
- **BS-0002.** Given a user is an admin of an organization that manages an opportunity's program, when they send `PUT {"enabled": true}` to the opportunity's microplanning endpoint, microplanning is turned on for that opportunity and the response is `{"enabled": true}`.
- **BS-0003.** Given a user is an admin of an organization that manages an opportunity's program, when they send `PUT {"enabled": false}`, microplanning is turned off for that opportunity's own setting.
- **BS-0004.** Given a user has all-organization access (Labs/ACE), they can read and change an opportunity's microplanning setting through the API, the same as a managing organization's admin.
- **BS-0005.** Given a user is an admin of the organization running an opportunity but not of one managing it, when they call the microplanning endpoint, they get a 404.
- **BS-0006.** Given an API token with only the `read` scope, `GET` on the microplanning endpoint works and `PUT` is refused.
- **BS-0007.** When a `PUT` body's `enabled` is anything other than JSON `true` or `false`, the API answers 400 and changes nothing.
- **BS-0008.** When a `PUT` body is not JSON, the API answers 415.
- **BS-0009.** Given the `microplanning` flag does not exist yet, when a caller sends `PUT {"enabled": true}`, the API answers 400 and does not create the flag.
- **BS-0010.** `enabled` is true when microplanning is on for the opportunity itself, for its program, or for everyone. Microplanning turned on for an organization or a user does not count.
- **BS-0011.** A `PUT` changes only the opportunity's own setting. It never changes the setting for the program or for everyone.
- **BS-0012.** Given a staff member opened a flag on the Toggles page, when that flag's opportunities change before they save (for example through the API), the Toggles page refuses the save, so it can't undo the change.
- **BS-0013.** Given microplanning was just turned on or off for an opportunity, the next request for that opportunity sees the new state, not a cached old one.

---

### Stories from PR 1945

[Sources](#pr-1945)

- **BS-0014.** Given a visit was flagged because a form validation rule's question path could not be parsed, wherever the visit's flags are shown (the visit detail page, the worker page and the flag counts), that flag appears with the label "Invalid Rule".

---

### Stories from PR 1942

[Sources](#pr-1942)

- **BS-0015.** Given the `solicitations` switch is on, every Monday at 06:00 UTC the admins of each program manager organization get an email listing the applications submitted to that organization's solicitations in the 7 days before the email is sent.
- **BS-0016.** An organization's admins get one digest email a week, covering all of that organization's solicitations.
- **BS-0017.** The digest lists only the solicitations that received at least one application in the past week, each with its own list of applications.
- **BS-0018.** For each application, the digest shows the applicant's name and the application's status at the time the email is sent, not at the time it was submitted. For example, an application submitted and rejected in the same week shows as "Rejected".
- **BS-0019.** In the digest, an application that is shortlisted has a "(shortlisted)" marker next to its status.
- **BS-0020.** Each solicitation in the digest links to the received applications page, filtered to that solicitation.
- **BS-0021.** Draft and withdrawn applications never appear in the digest.
- **BS-0022.** Given an organization received no applications in the past week, its admins get no digest email that week.
- **BS-0023.** Given the `solicitations` switch is off, no digest emails are sent.
- **BS-0024.** Given an organization is no longer marked as a program manager, its admins get no digest, even if its solicitations received applications.
- **BS-0025.** Given the digest email for one organization fails, the digests for the other organizations are still sent.

---

### Stories from PR 1934

[Sources](#pr-1934)

- **BS-0026.** Given a Network Manager submits an invoice for Program Manager review, the members of the PM organization that runs the invoice's program get an email.
- **BS-0027.** The invoice-submitted email has the subject "[<opportunity name>] Invoice <invoice number> Submitted for Your Review".
- **BS-0028.** The invoice-submitted email names the opportunity, the invoice number and the amount, and has a button that opens the invoice's review page.
- **BS-0029.** Members of the program's PM organization who have the viewer role do not get the invoice-submitted email.
- **BS-0030.** Nobody in the Network Manager's organization, and nobody in any other PM organization, gets the invoice-submitted email.
- **BS-0031.** Given the invoice-submitted email fails to send, the invoice's submission still goes through: the email is sent after the submit is saved, and a mail failure does not undo or block it.

---

### Stories from PR 1812

[Sources](#pr-1812)

- **BS-0032.** Given the `solicitations` switch is on, a user with LLO Directory access sees a Solicitations tab in the LLO Directory that lists the EOIs and RFPs of every program manager organization.
- **BS-0033.** The LLO Directory's Solicitations tab leaves out the solicitations of organizations that are no longer program managers.
- **BS-0034.** On the LLO Directory's Solicitations tab, solicitations of test organizations are hidden by default, as on the Contacts tab, and the Test toggle shows them.
- **BS-0035.** Given the `solicitations` switch is off, the LLO Directory has no Solicitations tab, its URLs return 404, and the directory does not count solicitations.
- **BS-0036.** The LLO Directory, including its Solicitations tab, is only for users with LLO Directory access. An admin of a program manager organization without that access does not get it; they manage their solicitations from their own organization's pages.
- **BS-0037.** When a user with LLO Directory access clicks New Solicitation on the Solicitations tab, they are asked which program manager organization the solicitation is for, then taken to that organization's usual solicitation form.
- **BS-0038.** Each row on the LLO Directory's Solicitations tab offers the existing Edit and Invitations pages, and Close and Cancel in the directory's popup.
- **BS-0039.** Given a solicitation is scheduled, its row on the LLO Directory's Solicitations tab offers Invitations.
- **BS-0040.** After a user finishes a row action (Edit, Invitations, Close or Cancel) started from the LLO Directory's Solicitations tab, they return to the same filtered listing.
- **BS-0041.** The return address a solicitation page is given is followed only when it is on this site; otherwise the user goes to the solicitation list.
- **BS-0042.** Given a solicitation was closed, cancelled or scheduled after the directory page loaded, when the user tries to close or cancel it from the directory, the popup says the solicitation has changed and offers a Reload button instead of the form.
- **BS-0043.** A user with LLO Directory access can manage any program manager organization's solicitations without being a member of it: everything an admin of that organization can do, including edit, invitations, unschedule, close, cancel, the review team, received applications and the bulk shortlist, unshortlist and reject actions.
- **BS-0044.** Solicitation pages of an organization that is not a program manager return 404, also for users with LLO Directory access.

---

### Stories from PR 1897

[Sources](#pr-1897)

- **BS-0045.** Given a user is an admin of an organization with admin access to an opportunity, when they send `POST /api/opportunities/<uuid>/workers/message/` with 1 to 100 `usernames`, a `body` and an optional `title`, each of those workers gets the message as a push notification, and the response is `202` with the usernames.
- **BS-0046.** Given a message sent through the API has no `title`, the workers get it with the same default title the Send Message page uses.
- **BS-0047.** Given any username in a message request is not a worker who accepted the opportunity, no worker is sent the message, and the response is a `400` listing the usernames that failed.
- **BS-0048.** Given a user has all-organization access (`ALL_ORG_ACCESS`), they can send messages to an opportunity's workers through the API, the same as an admin of an organization with admin access to it.
- **BS-0049.** Given a caller is neither an admin of an organization with admin access to the opportunity nor an all-organization access user, when they call the message endpoint, they get a `404`.
- **BS-0050.** Given an OAuth token without the `write` scope, a call to the message endpoint is refused.
- **BS-0051.** A message request with no usernames or more than 100 usernames is refused, and nothing is sent.
- **BS-0052.** Given an admin selected workers on the Send Message page, when one of them stops being a worker who can get messages before the message is sent, the page shows the form again with an error on the selected workers instead of sending.
- **BS-0053.** Given a signed-in caller without access to the opportunity calls the message, suspend or unsuspend endpoint, a `permission_denied` security event is logged before the `404` is returned.

---

### Stories from PR 1902

[Sources](#pr-1902)

- **BS-0054.** Given a visit import file has a row that changes a visit to rejected with a blank or whitespace-only reason, when the file is imported, the whole import fails and no visit in the file is changed.
- **BS-0055.** When an import fails because rejections have no reason, the message names the visits: "Visit status import failed: Rejected reason is required for rejected visit: <visit id>" (or "visits" for more than one).
- **BS-0056.** The missing-reason error names every affected visit in the file, not only those in the first batch processed.
- **BS-0057.** The missing-justification error for flagged visits names every affected visit in the file, not only those in the first batch processed.
- **BS-0058.** Given a visit is already rejected, when an import row keeps it rejected with no reason, the import accepts the row and the visit keeps its current reason, so re-importing an export that contains system-rejected visits without a reason still works.
- **BS-0059.** Given the same visit id appears in several rows of an import file, the reason check is applied to the last row for that visit, the one that is applied.
- **BS-0060.** The import result's rejected count goes up when a row changes a visit's status to rejected, not when it only changes the reason text.
- **BS-0061.** Given a visit import has finished, the result shows how many visits were approved and how many were rejected.
- **BS-0062.** The import result lists at most 10 visit ids per problem, followed by "and N more" when there are others.
- **BS-0063.** Given a visit import failed, the upload status widget shows a red "Failed. View details." link instead of "All done! View status.".
- **BS-0064.** The visit import result modal dims the page behind it instead of turning it black.
- **BS-0065.** Given an uploaded file can't be read (rows of different lengths, a CSV that isn't UTF-8 or is malformed, an XLSX that isn't a workbook), the visit, payment and review imports fail with "The file could not be read. Check that it is a CSV (UTF-8) or XLSX file with the same columns in every row."
- **BS-0066.** Given an import file has rows with an invalid or blank status, the import fails with a message that gives the number of such rows, names their visits and lists the allowed status values.
- **BS-0067.** Given a visit import fails for any other, unexpected reason, the result says "Unexpected error during visit status import. Please try again."
- **BS-0068.** When a visit import finishes, successfully or not, the uploaded file is deleted from storage.

---

### Stories from PR 1899

[Sources](#pr-1899)

- **BS-0069.** Given a user belongs to more than one organization and Connect has no organization remembered for them, when they log in, they are asked to choose the organization they want to work in.
- **BS-0070.** Given a user belongs to only one organization, when they log in, they are not asked to choose an organization.
- **BS-0071.** Given a user belongs to several organizations and their remembered organization is still one of theirs, when they log in, they are not asked to choose and go to that organization.
- **BS-0072.** Given a user's remembered organization is one they are no longer a member of, when they log in, they are asked to choose an organization.
- **BS-0073.** Given a user chooses an organization on the picker, Connect opens that organization and remembers it as the one they are working in.
- **BS-0074.** The organization picker only lets a user choose one of their own organizations. Choosing any other is refused with an error on the form.
- **BS-0075.** Given a user last opened a page of one of their organizations, when they open a page whose URL names no organization (such as the solicitations marketplace), that page uses the organization they last opened, not their first one.
- **BS-0076.** Background requests from an open page (htmx polls and `fetch()` calls) never change the organization Connect remembers for the user; only opening a page does.
- **BS-0077.** Given a user creates a new organization, the new organization becomes the one they are working in before they are sent on to the next page.

---

### Stories from PR 1888

[Sources](#pr-1888)

- **BS-0078.** Given a manager saves work area assignments on the microplanning map, when any area being given a new worker is excluded or inaccessible, nothing in the request is saved and the error toast names the blocked areas.
- **BS-0079.** Given an API client sends a work area bulk update in which an area being given a new worker is excluded or inaccessible, none of the request's edits are saved (other field edits included), and the response is a `400` of the form `{"error": ..., "blocked_work_areas": [{"id", "slug", "status"}]}`.
- **BS-0080.** Given work areas are moved from one worker to another (on the map or through the API), each worker who lost areas gets one "Work Areas Reassigned" push asking them to sync their app, so unsent forms reach the server.
- **BS-0081.** Given work areas are given to a worker (on the map or through the API), that worker gets the "New Work Areas Assigned" push.
- **BS-0082.** Notifications about an assignment or reassignment are sent only once the change has been saved.
- **BS-0083.** A work area moved to a different worker keeps its status.
- **BS-0084.** A work area whose worker is removed becomes "not visited".
- **BS-0085.** Given a work area is assigned to the worker it already has, it is not synced to CommCare HQ again and no notification is sent for it. In the API, that area's other field edits are still sent to HQ.
- **BS-0086.** Given an assignment's CommCare HQ update fails for a chunk of work areas, those areas keep their old worker and status, and no notification is sent for them.
- **BS-0087.** Given a visit changes a work area's status while an assignment for that area is being saved, the saved area keeps the status the visit set, not the one read before.
- **BS-0088.** A work area bulk update API request that lists the same work area ID more than once gets a `400`, as on the map.

---

### Stories from PR 1877

[Sources](#pr-1877)

- **BS-0089.** Given the `learn_less_opportunities` flag is off, when a program automation API request to create an opportunity leaves out `learn_app` or sends it as null, it is refused with the same error as before ("This field is required." or "This field may not be null.").
- **BS-0090.** Given the `learn_less_opportunities` flag is on for the program manager's organization or for the calling user, when a create request leaves out `learn_app` or sends it as null, an opportunity without a Learn app is created and the response returns `learn_app: null`.
- **BS-0091.** An opportunity created without a Learn app through the automation API uses the Deliver app's HQ API key and HQ server.
- **BS-0092.** For an opportunity created without a Learn app, the check that the HQ API key can create mobile workers runs on the Deliver app's key, and a refusal is reported under `deliver_app.api_key`.
- **BS-0093.** Automation API create requests that include a Learn app behave exactly as before.
- **BS-0094.** The data export's single-opportunity endpoint returns `learn_app: null` for an opportunity without a Learn app, and the API schema shows that `learn_app` can be null.
- **BS-0095.** The data export's opportunity list includes opportunities without a Learn app.

---

### Stories from PR 1912

[Sources](#pr-1912)

- **BS-0096.** Given a deploy to an environment, when the deploy runs, database migrations run once for the whole deploy, not once per web server.
- **BS-0097.** Given a deploy, the migrations finish before any new web container starts.
- **BS-0098.** Given a migration fails during a deploy, the deploy stops and the containers already running keep serving.
- **BS-0099.** Given a web container starts, it only starts the web server and does not run migrations itself.

---

### Stories from PR 1661

[Sources](#pr-1661)

- **BS-0100.** When a payment unit is created, it gets a first pay rate (the Initial Pay Rate) with the unit's pay, taking effect on the day the unit is created.
- **BS-0101.** When a payment unit's pay is edited, its Active Pay Rate is changed to the new pay, so the pay rate history always matches the pay in use. In this release the edit changes the existing rate rather than adding a new one.
- **BS-0102.** After the deploy, every payment unit that existed before it (in active, ended and not-yet-started opportunities) has exactly one pay rate, matching its current pay.
- **BS-0103.** A pay rate created for an existing payment unit by the backfill takes effect on the opportunity's start date if that date has passed, otherwise on the day the backfill ran.
- **BS-0104.** A payment unit's first pay rate (Initial Pay Rate or backfilled rate) has no "workers notified" date, because a unit's first rate is not a change.
- **BS-0105.** Pay rates cannot be deleted, except when their opportunity is deleted or when sample data is regenerated.
- **BS-0106.** Running `./manage.py backfill_pay_rates` again creates a pay rate only for payment units that have none, so re-running it never duplicates rates.
- **BS-0107.** `./manage.py backfill_pay_rates --dry-run` reports the payment units that have no pay rate without creating any.
- **BS-0108.** In the de-identified copy of the database, the emails of the people who created, edited or cancelled a pay rate are removed.

---

### Stories from PR 1895

[Sources](#pr-1895)

- **BS-0109.** On the invoice review page, every invoice field is disabled and greyed out.
- **BS-0110.** Given an invoice is pending Network Manager review, the Network Manager can still edit its Service Delivery Notes on the review page.
- **BS-0111.** On the invoice review page, the "Specify in USD" toggle stays usable and switches the amounts shown.
- **BS-0112.** On the create invoice page, the Invoice ID, Generation date and service delivery amount fields look disabled and can't be edited, and the invoice is still saved with those values.
- **BS-0113.** The Total Budget field on the opportunity budget page, which can't be edited, looks disabled like other disabled fields.

---

### Stories from PR 1891

[Sources](#pr-1891)

- **BS-0114.** In production, each run of a periodic (Celery beat) task reports to a Sentry Crons monitor named after the task.
- **BS-0115.** In production, when a periodic task run fails, Sentry raises an issue for that task's monitor.
- **BS-0116.** In production, when a periodic task run takes longer than its monitor's maximum runtime, Sentry raises an issue.
- **BS-0117.** In production, when a periodic task does not start on schedule, Sentry raises an issue.
- **BS-0118.** Celery's built-in `celery.backend_cleanup` and the hourly `update_solicitation_statuses` task are not monitored.
- **BS-0119.** Outside production (staging, local development and tests), periodic tasks report nothing to Sentry Crons.

---

### Stories from PR 1871

[Sources](#pr-1871)

- **BS-0120.** Given a payment unit has optional deliver units, a worker's visits to those optional units don't count toward the payment unit's total visit limit (`max_total`); only visits to required deliver units do.
- **BS-0121.** Given a payment unit has optional deliver units, a worker's visits to those optional units don't count toward the daily visit limit (`max_daily`); only visits to required deliver units do.
- **BS-0122.** Given a worker's claim or claim limit has ended, a visit to an optional deliver unit is still marked over limit.
- **BS-0123.** On the payment unit form, the total and daily visit limit fields each show the help text "Required deliver units only.".
- **BS-0124.** The worker dashboard's "used today" figure counts only visits to required deliver units.
- **BS-0125.** When an automation API caller creates a payment unit without `required_deliver_units`, the API answers 400 (it used to answer 201), as the web form already refuses one.
- **BS-0126.** When a program manager decreases visits for existing workers, the lowest allowed number is the worker's visits to their busiest required deliver unit of that payment unit; visits to optional deliver units are not counted.
- **BS-0127.** Visits that were marked over limit before this change stay over limit; they are not re-checked under the new rule.

---

### Stories from PR 1906

[Sources](#pr-1906)

- **BS-0128.** Given a staff user has access to all organizations, when they open an organization that is not a program manager (for example a network manager), they don't see "My solicitations" or "Applications".
- **BS-0129.** A staff user with access to all organizations cannot create solicitations in an organization that is not a program manager.
- **BS-0130.** A staff user with access to all organizations cannot create programs in an organization that is not a program manager.
- **BS-0131.** Within a program manager organization, a staff user with access to all organizations can still manage its solicitations and programs, as its admins can.
- **BS-0132.** Given a user was sent to create an organization with `?next=` set to a path on this site, after creating the organization they are taken to that path.
- **BS-0133.** Given `?next=` on the create-organization page is not a path on this site, it is ignored after the organization is created.

---

### Stories from PR 1898

[Sources](#pr-1898)

- **BS-0134.** On the received applications page, applications still under review are listed before all others.
- **BS-0135.** The order of the received applications list is stable, so a row keeps its place across pages.
- **BS-0136.** On the received applications page, a shortlisted application is shown with a filled star and one that isn't with an empty star.
- **BS-0137.** When a program manager shortlists the selected applications, they are first asked to confirm, and the confirmation says how many applications are affected.
- **BS-0138.** When a program manager takes the selected applications off the shortlist, they are first asked to confirm, and the confirmation says how many applications are affected.
- **BS-0139.** Given a solicitation is scheduled or active, its row menu in the solicitation list has "Invite Organizations", which opens the invitations page.
- **BS-0140.** Given a solicitation is a draft, closed or cancelled, its row menu has no "Invite Organizations".

---

### Stories from PR 1872

[Sources](#pr-1872)

- **BS-0141.** Given the `learn_less_opportunities` flag is on, the opportunity create and edit forms show a "This opportunity uses a Learn app" toggle on the Apps card.
- **BS-0142.** Given the `learn_less_opportunities` flag is off, the toggle isn't shown and the create and edit forms look and behave as before.
- **BS-0143.** On the create page the flag applies at the user level and the program manager's organization level; on the edit page it also applies for the opportunity and for its program.
- **BS-0144.** Given an opportunity already has no Learn app, its edit page still shows the toggle after the flag is turned off.
- **BS-0145.** When a Program Manager turns the toggle off, the Learn app fields are hidden and not required, anything they post is ignored, and the opportunity is saved without a Learn app.
- **BS-0146.** Given an opportunity has no Learn app, its Deliver app is set up as usual and the HQ API key is checked against the Deliver app only.
- **BS-0147.** Given workers have joined an opportunity, the toggle is disabled on the edit page, and the hint says "Learn and Deliver apps, whether the opportunity uses a Learn app, and the API key cannot be changed after Connect Workers have joined."
- **BS-0148.** Given a worker joins after a Program Manager opened the edit page, when the Program Manager saves a change that adds or removes the Learn app, the change is refused.
- **BS-0149.** An opportunity without a Learn app gets no learning credential.
- **BS-0150.** On the edit page of an opportunity without a Learn app, the credential Learn level field is hidden, and switching an opportunity to no Learn app clears its credential Learn level.
- **BS-0151.** On the edit page of an opportunity without a Learn app, an admin can still replace the API key.
- **BS-0152.** When an opportunity without a Learn app syncs its app structure, it skips the Learn app and still syncs the Deliver app's deliver units.
- **BS-0153.** For an opportunity without a Learn app, the worker list and the Learn tab count no Learn modules, and a worker never shows a learning completion date.

---

### Stories from PR 1894

[Sources](#pr-1894)

- **BS-0154.** Given a user is an admin of a program manager organization for an opportunity, when they send `POST /api/opportunities/<uuid>/workers/suspend/` with 1 to 100 `usernames` and an optional `reason`, those workers are suspended on the opportunity and the response lists the usernames it suspended.
- **BS-0155.** Given a user is an admin of a program manager organization for an opportunity, when they send `POST /api/opportunities/<uuid>/workers/unsuspend/` with 1 to 100 `usernames`, those workers are unsuspended and the response lists the usernames it unsuspended.
- **BS-0156.** Given any username in a suspend or unsuspend request is not a worker on the opportunity, no worker's suspension changes, and the response is a `400` listing those usernames.
- **BS-0157.** Given a worker is already suspended, suspending them again through the API keeps their original suspension reason and date.
- **BS-0158.** Given a worker is already suspended, suspending them again from the worker page keeps their original suspension reason and date.
- **BS-0159.** Given a user has all-organization access (`ALL_ORG_ACCESS`), they can suspend and unsuspend workers through the API, the same as a program manager admin.
- **BS-0160.** Given a caller is not a program manager admin for the opportunity or an all-organization access user, including an admin of the organization running the opportunity, the suspend and unsuspend endpoints answer `404`.
- **BS-0161.** Given an OAuth token without the `write` scope, a call to the suspend or unsuspend endpoint is refused.
- **BS-0162.** A suspend or unsuspend request with no usernames or more than 100 usernames is refused, and nothing changes.

---

### Stories from PR 1884

[Sources](#pr-1884)

- **BS-0163.** When a login with a username and password is refused (the login page, the Django admin login or the OAuth password grant), the system logs a `login_failed` security event with the username given and the client IP.
- **BS-0164.** When a login by email address is refused, the `login_failed` event names the account the address belongs to by its user ID, never the address itself. If two accounts hold the address, it names the account that verified it.
- **BS-0165.** When a login is refused and the username given is a phone number, the phone number is not logged. If the digits are an account's username, the event names that account by its user ID instead.
- **BS-0166.** When a user starts a session, by password or through CommCare HQ, the system logs a `login_succeeded` security event with the user and client IP.
- **BS-0167.** When a user logs out, the system logs a `logout` security event.
- **BS-0168.** When an OAuth access token is issued, the system logs an `oauth_token_issued` security event with the application's client ID.
- **BS-0169.** When a user changes or sets their password, or an admin changes it in the Django admin, the system logs a `password_changed` security event; for the admin case it names the admin as the actor.
- **BS-0170.** When a password is replaced through the emailed reset link, the system logs a `password_reset` security event.
- **BS-0171.** When an email address on an account is added, removed or changed, by the user or in the Django admin, the system logs an `email_changed` security event.
- **BS-0172.** When an API request is refused with a `401` (bad or missing credentials), the system logs an `auth_failed` security event.
- **BS-0173.** When an API request from an authenticated caller is refused with a `403`, the system logs a `permission_denied` security event with the user and how they authenticated.
- **BS-0174.** When an API request is refused by a throttle (`429`), the system logs a `throttled` security event.
- **BS-0175.** When any other `401`, `403` or `429` response is sent (a CSRF failure, a refused page, an allauth rate limit), the system logs a `request_denied` security event with the status.
- **BS-0176.** Given a signed-in user opens an organization, program or opportunity page they may not see, the page still answers `404`, and the system logs a `permission_denied` security event with `status=404`.
- **BS-0177.** The organization, program and opportunity access checks log an organization, program or opportunity in the URL that does not exist the same way as one the user may not see: as `permission_denied status=404`.
- **BS-0178.** Given a signed-in user is refused by an export or import ownership check, or asks the `/export/` API for an opportunity, program or organization they are not a member of, the response is still a `404` and the system logs it as a refusal.
- **BS-0179.** When `/status/` is requested with a missing or wrong token, the response is still a `404` and the system logs a `health_check_denied` security event.
- **BS-0180.** When worker data leaves Connect (a generated export file is downloaded, an `/export/` API GET succeeds, or the audit report CSV or invoice line items are downloaded), the system logs a `data_exported` security event naming the requesting user and the export.
- **BS-0181.** A security event logged while handling a request carries the URL pattern (never the path), the organization slug and opportunity ID from the URL, the signed-in user, the client IP and a request ID shared by all events from that request.
- **BS-0182.** Security events never contain passwords, tokens, email addresses or phone numbers. A logged text value that is not a plain token (or holds an `@`) is written as `?`, so a caller cannot forge a log line through a username.
- **BS-0183.** All security events are written as `security_event event=<name> key=value ...` lines by the `connect.security` logger, with the same event names and format as ConnectID.

---

### Stories from PR 1896

[Sources](#pr-1896)

- **BS-0184.** Given a reviewer opens a visit's Reject modal, when they submit it with the reason empty, the browser blocks the submit.
- **BS-0185.** When a reject request (from the single-visit Reject modal or Reject All) reaches the server with a missing, empty or whitespace-only reason, the server answers 400 and the visits stay as they were.

---

### Stories from PR 1890

[Sources](#pr-1890)

- **BS-0186.** Network manager and program manager organizations no longer get the "Reminder: Please Review Pending Deliveries" email on the 25th of each month.

---

### Stories from PR 1869

[Sources](#pr-1869)

- **BS-0187.** Given the `solicitations` switch is on, a member of an organization opens "My reviews" and sees the organization's solicitations that they are assigned to as a reviewer or observer.
- **BS-0188.** "My reviews" lists only the current organization's solicitations. Given a user is assigned in two organizations, switching organization changes the list.
- **BS-0189.** Cancelled solicitations are left out of "My reviews".
- **BS-0190.** The "My reviews" sidebar item appears only for users assigned to at least one of the current organization's solicitations that isn't cancelled.
- **BS-0191.** While a user is on the "My reviews" page, the sidebar highlights "My reviews", not "My solicitations".
- **BS-0192.** The email telling a user they were assigned to a solicitation's review team links to their "My reviews" page.
- **BS-0193.** Only members of an organization can open that organization's "My reviews" page.

---

### Stories from PR 1810

[Sources](#pr-1810)

- **BS-0194.** When a worker installs an opportunity's learn or deliver app from Connect, the install URL Connect gives asks CommCare HQ for the latest version of the app (`latest=true`).
- **BS-0195.** The `install_url` in the data export's opportunity data asks CommCare HQ for the latest version of the app, the same as the mobile install URL.

---

### Stories from PR 1745

[Sources](#pr-1745)

- **BS-0196.** Given HQ refuses the selected API key, the domain select on the opportunity setup page says "CommCare HQ refused this API key. Check that it is still active, or select another key." instead of staying on "Loading...".
- **BS-0197.** Given HQ can't be reached, fails or times out while listing domains, the domain select says "Couldn't load domains from CommCare HQ. Try again.".
- **BS-0198.** Given HQ answers the domain list with a 404, the domain select says HQ couldn't be loaded ("Couldn't load domains from CommCare HQ. Try again."), not that the key was refused.
- **BS-0199.** Given the HQ server's URL is malformed, the domain and app selects show their "Couldn't load ... from CommCare HQ. Try again." message.
- **BS-0200.** Given the API key can see no project spaces, the domain select says "No project spaces found for this API key.".
- **BS-0201.** Given HQ refuses access to a project space's apps, the app select says "CommCare HQ refused access to this project space's apps. Check that the API key's user can see its applications, or select another domain.".
- **BS-0202.** Given HQ can't be reached, fails or times out while listing apps, the app select says "Couldn't load apps from CommCare HQ. Try again.".
- **BS-0203.** Given a project space has no apps, the app select says "No apps found in this project space.".
- **BS-0204.** Given every app in a project space is already used by an active opportunity, the app select says "All apps in this project space are already used by active opportunities.".
- **BS-0205.** Given the selected API key isn't the user's own (for example a colleague's key shown on an Edit page), the domain and app selects say "Select one of your own API keys to load project spaces and apps.".
- **BS-0206.** The domain and app selects only ever use the signed-in user's own API keys; a colleague's key is never used to list project spaces or apps.
- **BS-0207.** Given the domain sent to the app select isn't a valid project space name, the select says "This isn't a valid project space name. Select another domain." and HQ is not called.
- **BS-0208.** HQ calls made while loading the setup page's domain list, app list or API key access check give up after 25 seconds for the whole request, so the user sees a message instead of a gateway timeout (504).
- **BS-0209.** Before a domain is picked, the Learn and Deliver app selects say "Select a Domain to load applications." instead of "Loading...".
- **BS-0210.** When the setup form is submitted with the app select still on its placeholder, the form says the field is required.
- **BS-0211.** Given an HQ app has no name, the app select shows the app's id for it instead of "Unreleased - None".
- **BS-0212.** When a user adds an API key that has a character HQ keys never contain (such as an invisible character), the key is refused with "The API key has a character that isn't in CommCare HQ API keys. Copy it from HQ again.".

---

### Stories from PR 1887

[Sources](#pr-1887)

- **BS-0213.** Given a caller can access an opportunity's exports, when they send `GET /export/opportunity/<opp_id>/invoice/<invoice_id>/`, they get that invoice with the same fields as the v2 invoice list plus `line_items`.
- **BS-0214.** An invoice's `line_items` from the invoice detail endpoint are the rows the invoice review page shows, with the same numbers.
- **BS-0215.** Each line item from the invoice detail endpoint gives the worker pay, the org pay and the total pay, each in local currency and in USD.
- **BS-0216.** Each line item from the invoice detail endpoint gives the id of its payment unit, so it can be matched to the payment unit and completed work exports.
- **BS-0217.** When a caller asks the invoice detail endpoint for an invoice that belongs to a different opportunity than the one in the URL, they get a 404.
- **BS-0218.** When a caller asks the invoice detail endpoint for an invoice of an opportunity they can't see, they get a 404.
- **BS-0219.** The v2 invoice list (`/export/opportunity/<opp_id>/invoice/`, `version=2.0`) returns each invoice's `invoice_id`, the same id as in the invoice review page's URL, which callers pass to the invoice detail endpoint.
- **BS-0220.** The v2 invoice list returns each invoice's `status`, `start_date` and `end_date`.
- **BS-0221.** The v2 invoice list returns `exchange_rate_value`, the exchange rate itself, while `exchange_rate` stays the id of the exchange rate record.
- **BS-0222.** The v1 invoice list CSV keeps the columns it had, in the same order.

---

### Stories from PR 1875

[Sources](#pr-1875)

- **BS-0223.** On the Applications page, a program manager can select applications that are under review and shortlist them in one action. Each one is marked shortlisted and stays under review.
- **BS-0224.** A program manager can select shortlisted applications and take them off the shortlist in one action. Each one stays under review.
- **BS-0225.** A program manager can select applications under review and reject them in one action. Each one moves to rejected.
- **BS-0226.** Before a bulk reject goes through, the program manager is asked to confirm it.
- **BS-0227.** When an application is shortlisted, its applicant gets one email saying so. An application that was already shortlisted is not emailed again.
- **BS-0228.** When an application is taken off the shortlist, its applicant gets one email about it.
- **BS-0229.** When an application is rejected, its applicant gets one email about it.
- **BS-0230.** Only applications under review can be selected for or changed by the bulk shortlist, unshortlist and reject actions.
- **BS-0231.** Only admins of the program manager organization that owns the applications can use the bulk shortlist, unshortlist and reject actions; reviewers cannot.
  - Superseded by: BS-0043 (PR 1812 also lets LLO Directory users take these actions)
- **BS-0232.** The Applications page's filters open in the same filter modal used across Connect.

---

### Stories from PR 1721

[Sources](#pr-1721)

- **BS-0233.** On the create invoice page, for both service delivery and custom invoices, there is a "Bill to" dropdown listing the active billed entities, with the default entity pre-selected.
- **BS-0234.** A billed entity that is not active does not appear in the "Bill to" dropdown.
- **BS-0235.** "Bill to" is required when creating an invoice: the dropdown has no blank choice.
- **BS-0236.** When a user creates an invoice, the entity chosen under "Bill to" is saved on the invoice.
- **BS-0237.** When an invoice's PDF is downloaded, its "Bill to" section prints the name and address of the entity saved on that invoice, not a fixed address.
- **BS-0238.** In the monthly invoice export, each invoice's PDF prints the entity saved on that invoice.
- **BS-0239.** Given an invoice is created without choosing an entity (for example by the automated monthly invoicing), it is billed to the entity that is the default at the time.
- **BS-0240.** Every invoice that existed before this change is billed to the seeded default, "Dimagi, Inc.", whose name and address are exactly what the PDF printed before, so those invoices' PDFs don't change.
- **BS-0241.** There is at most one default billed entity, and the default is always active.
- **BS-0242.** On the invoice review page, the invoice's saved "Bill to" entity is shown as read-only text, and is still shown after that entity is deactivated.
- **BS-0243.** In Django admin, an invoice's "Bill to" is read-only, so it can't be changed after the invoice is created.
- **BS-0244.** On the invoice PDF, long text with no spaces (for example a billed entity's name or address) wraps inside the page instead of running off its right edge.

---

### Stories from PR 1874

[Sources](#pr-1874)

- **BS-0245.** Given an opportunity in a low-value currency such as UGX, when an invoice's amount in local currency is 100,000,000 or more (for example 179,788,830 UGX), the invoice is saved with that amount, including by the automated monthly invoicing.
- **BS-0246.** A payment whose amount in local currency is 100,000,000 or more is saved with that amount.

---

### Stories from PR 1715

[Sources](#pr-1715)

- **BS-0247.** Given a Program Manager edits a payment unit, when they set its start or end date outside its opportunity's start and end dates, the payment unit form refuses it and names the opportunity date it crosses, for example "Start date can't be before the opportunity's start date (<date>)."
- **BS-0248.** When an automation API caller sends a payment unit whose start or end date falls outside its opportunity's dates, the API answers 400 and the unit is not saved.
- **BS-0249.** Only new or changed payment unit dates are checked against the opportunity's dates. Given a unit saved before this rule has dates outside its opportunity's, a Program Manager can still edit and save its other fields.
- **BS-0250.** Given a payment unit has a visit that isn't trial, its start date field is locked, and the field says "Start date can't be changed because this payment unit already has visits."
- **BS-0251.** Trial visits don't lock a payment unit's start date: given a unit has only trial visits, its start date can still be changed.
- **BS-0252.** A rejected visit locks a payment unit's start date as an approved one does, because a Network Manager can still approve it later.
- **BS-0253.** When a Program Manager moves a payment unit's start date to a date before today, the form refuses it with "Start date can't be in the past."
- **BS-0254.** A Program Manager can move a payment unit's start date to today, even if trial visits for the unit came in earlier today.
- **BS-0255.** Given a payment unit has a start date, when a Program Manager clears it, the form refuses it with "Start date can't be cleared once it has been set."
- **BS-0256.** When a Program Manager moves an opportunity's start date to after the start or end date of one of its payment units, the Budget page refuses it and names that payment unit and date, for example "Start date can't be after the start date of payment unit <name> (<date>)."
- **BS-0257.** When a Program Manager moves an opportunity's end date to before the end or start date of one of its payment units, the change is refused with an error naming that payment unit and date, on both the Budget page and the Edit opportunity page.
- **BS-0258.** When a Program Manager moves an opportunity's start date to a date before today, the Budget page refuses it with "Start date can't be in the past." Moving it to today is allowed.
- **BS-0259.** Given an opportunity's start day has passed, its start date is locked on the Budget page, even if the opportunity has no visits that could be paid.
- **BS-0260.** On an opportunity's start day, its start date can still be changed until the opportunity gets a visit that isn't trial; from then on it is locked.
- **BS-0261.** Given an opportunity's start date is locked, the Budget page shows "Start date can't be changed once it has passed, or once the opportunity has visits." under the field.
- **BS-0262.** A locked start date, on the Budget page or on the payment unit form, is greyed out like other disabled fields.
- **BS-0263.** The date pickers on the payment unit form, the Budget page and the Edit opportunity page grey out the dates that the server would refuse.
- **BS-0264.** On the payment unit form, the start and end date help text gives the opportunity's dates, for example "Within the opportunity's dates: May 1, 2026 – Dec 31, 2026."
- **BS-0265.** Given an opportunity has payment units with dates, the help text of its start date says the latest date it can take (its first payment unit date), and the help text of its end date says the earliest date it can take (its last payment unit date).
- **BS-0266.** A date that is already saved can always be picked in its date picker, even if it falls outside the range the rules now allow, so a page whose dates nobody changed can still be saved.
- **BS-0267.** When a Program Manager sets an opportunity's end date to a date before today on the Edit opportunity page, the form refuses it with "End date can't be in the past."
- **BS-0268.** Given an opportunity's end date has passed, a Program Manager can still save the Edit opportunity page as long as they leave the end date unchanged.
- **BS-0269.** When a Program Manager sets an opportunity's end date on or before its start date on the Edit opportunity page, the form refuses it with "End date must be after start date", as the Budget page does.
- **BS-0270.** Given an opportunity has ended, when a Program Manager invites workers on the Edit opportunity page and the same submission extends the end date to today or later, the workers are invited.
- **BS-0271.** Given an opportunity has ended, when a Program Manager invites workers without extending the end date, the invite is refused with "This opportunity has ended. You cannot invite more workers."

---

### Stories from PR 1867

[Sources](#pr-1867)

- **BS-0272.** Given the `solicitations` switch is on, a logged-in user sees an "Invitations" tab on the marketplace that lists the private solicitations any of their organizations was invited to.
- **BS-0273.** The marketplace's Invitations tab lists only active solicitations. Draft, scheduled and closed solicitations never appear on it, even when the user's organization was invited.
- **BS-0274.** A private solicitation that none of the user's organizations was invited to never appears on their Invitations tab.
- **BS-0275.** A logged-out visitor sees only the marketplace's "Open to all" tab, not the Invitations tab.
- **BS-0276.** When a logged-out visitor opens `/solicitations/invited/`, they are sent to log in.
- **BS-0277.** The marketplace's filters open in the same filter modal used across Connect.
- **BS-0278.** The marketplace filter choices include values from the private solicitations the user's organizations were invited to.

---

### Stories from PR 1831

[Sources](#pr-1831)

- **BS-0279.** Given a Program Manager is on a solicitation's publish step, they can turn on a Schedule toggle and pick a go-live date instead of publishing straight away. The solicitation is then saved as Scheduled, and the page says "Solicitation scheduled to go live."
- **BS-0280.** Given a Program Manager publishes a solicitation with the Schedule toggle off, it goes live straight away, as before.
- **BS-0281.** The go-live date is a whole hour in UTC, and the field says "Time is in UTC."
- **BS-0282.** When a Program Manager schedules a solicitation with a go-live date that isn't in the future, the publish step refuses it with "The go-live date must be in the future."
- **BS-0283.** When a Program Manager schedules a solicitation with a go-live date on or after its application deadline, the publish step refuses it with "The go-live date must be before the application deadline."
- **BS-0284.** In the solicitation list, a scheduled solicitation shows a Scheduled badge with its go-live date.
- **BS-0285.** Until a scheduled solicitation goes live, other organizations can't see it or apply to it.
- **BS-0286.** Given a scheduled solicitation's go-live date has passed, the hourly status task makes it active, with no action from the Program Manager.
- **BS-0287.** A scheduled solicitation can't be edited.
- **BS-0288.** From a scheduled solicitation's review page, a Program Manager can publish it now or change its go-live date.
- **BS-0289.** From a scheduled solicitation's review page, a Program Manager can click "Move back to edit", which returns it to draft so it can be edited again.
- **BS-0290.** Once a scheduled solicitation has gone live, it can no longer be moved back to draft.
- **BS-0291.** Organizations can be invited to a solicitation while it is scheduled. Their invitation emails are held and sent when it goes live, and the confirmation says "Invited N organization(s). They'll be emailed when the solicitation goes live."
- **BS-0292.** Given a scheduled solicitation has invited organizations, when a Program Manager publishes it now, the held invitation emails are sent then.
- **BS-0293.** Each invited organization is emailed about a solicitation exactly once, whether it was invited before or after the solicitation went live.
- **BS-0294.** On the invitations page of a scheduled solicitation, a banner under the title says when it goes live and that the invitation emails go out then.
- **BS-0295.** Given an active solicitation's application deadline has passed, it is closed by the next run of the hourly status task, not at the moment of the deadline. Until that run, which can be up to an hour later, it is still listed and still accepts applications and invitations.
- **BS-0296.** Given a scheduled solicitation's application deadline passes before it went live, the hourly status task closes it without taking it live, and no invitation emails are sent.
- **BS-0297.** Given a solicitation's deadline has passed but the hourly task has not closed it yet, the marketplace shows it as "Closes today".

---

### Stories from PR 1777

[Sources](#pr-1777)

- **BS-0298.** The header's organization dropdown is replaced by a context selector button that shows the current organization's name. Clicking it opens a panel with three columns: Organizations, Programs and Opportunities.
- **BS-0299.** Given the current organization is a test organization, the context selector button in the header shows a "Test" badge next to its name.
- **BS-0300.** Given a user is on a page of an organization, program or opportunity, when they open the context selector, that organization, program and opportunity are already selected.
- **BS-0301.** The context selector preselects the page's program or opportunity only when the user is allowed to see it.
- **BS-0302.** A search box in the context selector filters all three columns at once.
- **BS-0303.** Every row in the context selector shows its total number of visits and its last visit date. A program's figures cover all of its opportunities, and an organization's cover all of its opportunities.
- **BS-0304.** In the context selector, each program and opportunity has a green dot when it is active and a grey dot when it is not.
- **BS-0305.** Hovering over a program's or opportunity's dot in the context selector shows its end date, and for a test or inactive opportunity, why it is not active.
- **BS-0306.** In the context selector, test organizations and test opportunities have a "Test" badge.
- **BS-0307.** The context selector lists all of the user's opportunities, test and inactive ones included.
- **BS-0308.** Given a user selects an organization in the context selector, when they press Apply or double-click the row, an admin of that organization goes to its Organization Home and a member goes to its opportunity list.
- **BS-0309.** Given a user selects a program in the context selector, when they press Apply or double-click the row, they go to the Programs list.
- **BS-0310.** Given a user selects an opportunity in the context selector, when they press Apply or double-click the row, they go to that opportunity's home page.
- **BS-0311.** The context selector's "See all" link opens the opportunity list, filtered by the selected program where the list allows it.
- **BS-0312.** The opportunity list opened from the context selector's "See all" link has its default filters (Active, not test) turned off, so it shows the same test and inactive opportunities as the selector.
- **BS-0313.** The context selector's footer shows the current selection and updates as the user changes it.
- **BS-0314.** The context selector's footer has a Clear button that clears the selection.
- **BS-0315.** The context selector's footer has a Create Organization button for users who may create an organization.
- **BS-0316.** Given a user belongs to no organization, the header shows a Create Organization link instead of the context selector.

---

### Stories from PR 1824

[Sources](#pr-1824)

- **BS-0317.** Given a network manager opens an opportunity's Payment Units tab, the table shows the "Worker pay per delivery" and "Org pay per delivery" columns, as it does for program managers.
- **BS-0318.** Only program managers see the edit link in an opportunity's Payment Units table; network managers see the pay columns but cannot edit payment units.

---

### Stories from PR 1748

[Sources](#pr-1748)

- **BS-0319.** Given a program admin replaces an opportunity's HQ API key on the Edit Opportunity page, when the key's HQ user can't create mobile workers in the learn or deliver project space, the key is refused and not saved.
- **BS-0320.** Given a user sets up an opportunity on the setup pages, when the chosen HQ API key's user can't create mobile workers in the learn or deliver project space, the key is refused.
- **BS-0321.** Given a caller creates a managed opportunity through the program API, when the HQ API key's user can't create mobile workers in the learn or deliver project space, the create is refused and no opportunity is created.
- **BS-0322.** Given HQ can't be reached to check whether an API key can create mobile workers, the user gets a "Could not reach CommCare HQ" error and the key is not accepted.
- **BS-0323.** Given a learn or deliver domain sent on the opportunity setup or Edit pages, or to the program API, is not a valid HQ project space name, it is refused.
- **BS-0324.** The mobile worker check runs only when an opportunity's API key or apps change, so saving an existing opportunity without changing them is not refused because of it.

---

### Stories from PR 1803

[Sources](#pr-1803)

- **BS-0325.** Given an HQ learn module has a time estimate in minutes, Connect stores it, and the mobile API gives it to the app as `time_estimate_minutes`.
- **BS-0326.** The mobile API's `time_estimate` for a learn module stays in whole hours, so older app versions keep working. When the module has a minutes estimate, `time_estimate` is the minutes rounded up to the next hour.
- **BS-0327.** Given an HQ learn module has both an hours and a minutes estimate that disagree, the minutes win, and the hours are worked out from the minutes.
- **BS-0328.** Given an HQ learn module has only an hours estimate (a form built before minutes existed), its minutes estimate is the hours × 60.
- **BS-0329.** After the deploy, every learn module that existed before it has a minutes estimate equal to its hours × 60.
- **BS-0330.** The program API's learn module data includes `time_estimate_minutes`.
- **BS-0331.** The Learn Modules table on the opportunity page shows each module's duration as, for example, "10 min", "1 hr" or "1 hr 30 min", instead of whole hours such as "1hr".
- **BS-0332.** Given a learn module already exists in Connect, a later learn form submission for it does not change its time estimate.

---

### Stories from PR 1854

[Sources](#pr-1854)

- **BS-0333.** Given ConnectID is temporarily unavailable (a network error, or an HTTP 404, 502, 503 or 504), when Connect adds invited users to an opportunity, it tries again later instead of dropping the invites.
- **BS-0334.** Connect retries adding invited users up to 5 times, waiting 30 seconds before the first retry and doubling the wait each time, up to 300 seconds.
- **BS-0335.** Given ConnectID is still unavailable after the last retry, the invite task fails and the error is reported to Sentry.
- **BS-0336.** Given ConnectID answers with an error that is not temporary (such as 401 Unauthorized), Connect does not retry adding the invited users; the task fails straight away and the error is reported to Sentry.

---

### Stories from PR 1779

[Sources](#pr-1779)

- **BS-0337.** Given the `solicitations` switch is on, a program manager can open a solicitation's Review Team page and add members of their organization to it, each as a reviewer or an observer.
- **BS-0338.** Only members of the solicitation's organization can be added to its review team. Anyone else is refused.
- **BS-0339.** A person holds at most one role on a solicitation's review team. The member picker leaves out members who are already a reviewer or observer on that solicitation, and adding one again is refused.
- **BS-0340.** A program manager can remove people from a solicitation's review team.
- **BS-0341.** A solicitation's review team can be managed while it is a draft, scheduled, open or closed. Once it is cancelled, the review team can't be changed.
- **BS-0342.** The solicitations list has a "Review Team" column showing how many people are on each solicitation's review team, and the count links to its Review Team page.
- **BS-0343.** A solicitation's row menu in the solicitations list has "Manage Review Team", which opens its Review Team page.
- **BS-0344.** When a person is added to a solicitation's review team, they get one email saying which role they were given on which solicitation. Nobody else gets that email.
- **BS-0345.** The email telling a person they were added to a solicitation's review team has no link.
  - Superseded by: BS-0192 (PR 1869 links the email to the person's "My reviews" page)
- **BS-0346.** Removing a person from a solicitation's review team sends them no email.
- **BS-0347.** When a member is removed from an organization, they are also removed from the review teams of that organization's solicitations. Other people's review team places are kept.
- **BS-0348.** Only admins of the program manager organization that owns a solicitation can manage its review team.
  - Superseded by: BS-0043 (PR 1812 also lets LLO Directory users manage the review team)

---

### Stories from PR 1852

[Sources](#pr-1852)

- **BS-0349.** Given the `solicitations` switch is on, an admin of a program manager organization sees "Applications" in the sidebar under Solicitations. It opens a list of every response to their organization's solicitations.
- **BS-0350.** Draft and withdrawn applications are not responses: they are not listed on the Applications page.
- **BS-0351.** Each row on the Applications page shows the application's status, its average review score, the reviewers' recommendations, whether it is shortlisted, and its review progress.
- **BS-0352.** An application's review progress counts only reviews by the current reviewers of its solicitation. Reviews by observers don't count.
- **BS-0353.** An application's average score and recommendations use every submitted review of it.
- **BS-0354.** On My solicitations, a solicitation's Responses count opens the Applications page filtered to that solicitation.
- **BS-0355.** The Applications page can be filtered by solicitation.
- **BS-0356.** The Applications page can be filtered by application status.
- **BS-0357.** The Applications page can be filtered to shortlisted applications only.
- **BS-0358.** The Applications page's filters apply as soon as they change, and can be cleared.
  - Superseded by: BS-0232 (PR 1875 moves the filters into the filter modal used across Connect)
- **BS-0359.** Given the Applications page's solicitation filter names a solicitation of another organization, the page shows no applications.
- **BS-0360.** Only admins of a program manager organization can open its Applications page.
  - Superseded by: BS-0043 (PR 1812 also lets LLO Directory users open received applications)
- **BS-0361.** When the Applications page is sorted by a column, applications with the same value keep the same order, so a row doesn't move between pages.
- **BS-0362.** A breadcrumb that has no link is shown as plain text, not as a link.

---

### Stories from PR 1847

[Sources](#pr-1847)

- **BS-0363.** Given the `solicitations` switch is on, each solicitation card on the marketplace links to that solicitation's details page.
- **BS-0364.** A solicitation's marketplace details page shows its scope of work, budget range, deadline, country, delivery type, expected dates, contact email and attachments.
- **BS-0365.** Anyone, including a logged-out visitor, can open the details page of an open public solicitation.
- **BS-0366.** A private solicitation's details page can be opened by members of the organizations it invited and of the organization that posted it. Everyone else, including logged-out visitors, gets a 404.
- **BS-0367.** A solicitation's attachments download through Connect, and only for people who can see its details page. Anyone else gets a 404.
- **BS-0368.** Only open solicitations have a marketplace details page. Given a solicitation is a draft, not yet open, closed or cancelled, its details URL returns 404.
- **BS-0369.** Until the apply flow exists, the details page shows a disabled "Submit proposal" button for an RFP and a disabled "Express interest" button for an EOI.
- **BS-0370.** The email inviting an organization to a solicitation links to the solicitation's marketplace details page.
- **BS-0371.** The sidebar groups the solicitation pages under a collapsible "Solicitations" section, which holds "My solicitations" and "Marketplace".
  - Superseded by: BS-0349 (PR 1852 adds "Applications" to the section)
- **BS-0372.** The organization's own solicitation list is called "My solicitations" in the sidebar, in its heading and in its breadcrumbs.

---

### Stories from PR 1826

[Sources](#pr-1826)

- **BS-0373.** When a worker is invited to an opportunity, they get the invite SMS with the link to accept, and no push notification about the invite.
- **BS-0374.** When a worker's assigned task is completed, the "Task Completed" notification is not pushed to their phone. It appears in the app's notification list.
- **BS-0375.** Notifications other than "Task Completed", such as the task assignment notification, are still pushed to the worker's phone.

---

### Stories from PR 1768

[Sources](#pr-1768)

- **BS-0376.** Given the `solicitations` switch is on, an admin of a program manager organization can close one of its active solicitations from the row menu on the Solicitations list, which ends it before its deadline.
- **BS-0377.** Given the `solicitations` switch is on, an admin of a program manager organization can cancel one of its draft or active solicitations from the row menu on the Solicitations list.
- **BS-0378.** On the Solicitations list, a draft solicitation's row menu offers Cancel but not Close, and an active solicitation's row menu offers both Close and Cancel.
- **BS-0379.** A solicitation that is closed, cancelled or past its deadline offers neither Close nor Cancel.
- **BS-0380.** When an admin closes or cancels a solicitation, they must give a reason in the popup. An empty or spaces-only reason is refused and the solicitation stays as it was.
- **BS-0381.** The reason for closing or cancelling a solicitation can be at most 150 characters.
- **BS-0382.** Given a solicitation was closed or cancelled with a reason, the reason is saved and shown in a tooltip next to its status badge on the Solicitations list.
- **BS-0383.** Once a solicitation is closed or cancelled, it can't be edited, its invitations can't be managed and it can't be reopened: its Edit and invitations pages return 404.
- **BS-0384.** A cancelled solicitation stays Cancelled after its deadline passes.
- **BS-0385.** Only admins of the organization that owns a solicitation can close or cancel it. Everyone else gets a 404, and so does everyone when the `solicitations` switch is off.
  - Superseded by: BS-0043 (PR 1812 also lets LLO Directory users close and cancel any program manager organization's solicitations)

---

### Stories from PR 1801

[Sources](#pr-1801)

- **BS-0386.** Given the `solicitations` switch is on, anyone, including a visitor who is not logged in, can open the Marketplace at `/solicitations/`.
- **BS-0387.** The Marketplace lists only solicitations that are public and still open for applications. Private, draft, closed and cancelled solicitations never appear on it.
- **BS-0388.** A solicitation drops off the Marketplace as soon as its application deadline passes, without waiting for the hourly task to close it.
- **BS-0389.** The Marketplace shows 12 solicitations per page, the one with the soonest deadline first.
- **BS-0390.** Each Marketplace card shows the solicitation's title, type (RFP or EOI), posting organization, budget range with its currency and deadline in UTC, and its country and delivery type when they are set.
- **BS-0391.** On the Marketplace, RFP and EOI type badges have different colours.
- **BS-0392.** Marketplace cards never show a solicitation's questions, criteria or attachments.
- **BS-0393.** A Marketplace visitor can filter the list by type (RFP or EOI).
- **BS-0394.** A Marketplace visitor can filter the list by one or more countries and by one or more delivery types.
- **BS-0395.** A Marketplace visitor can filter by deadline: the next 30 days, 3 months or 6 months, or a custom From/To range. A custom range takes in the whole of its last day.
- **BS-0396.** The Marketplace's country and delivery type filters offer only values that some public, open solicitation uses. A filter with no options is left out.
- **BS-0397.** Given a Marketplace link submits a filter value that isn't offered (for example a stale country in a saved link, or a value only a private or closed solicitation uses), or a From date after the To date, the list is empty and the field's error is shown above it. A value from a private solicitation is refused the same way as one that doesn't exist.
- **BS-0398.** The Marketplace's page links keep the filters that are applied.
- **BS-0399.** The Marketplace shows "Clear filters" only when a filter is applied.
- **BS-0400.** A visitor who is not logged in sees the Marketplace without the sidebar.
- **BS-0401.** Given the `solicitations` switch is on, logged-in users have a "Marketplace" item in the sidebar, including users who belong to no organization.
- **BS-0402.** Given the `solicitations` switch is off, `/solicitations/` returns 404 and the sidebar has no "Marketplace" item.

---

### Stories from PR 1687

[Sources](#pr-1687)

- **BS-0403.** Given a user is an admin of the organization that owns or funds an opportunity's program, they can replace the opportunity's CommCare HQ API key on the Edit Opportunity page, also after workers have joined.
- **BS-0404.** Replacing an opportunity's API key on the Edit page leaves its HQ server and its learn and deliver apps as they were.
- **BS-0405.** Only admins of the organization that owns or funds an opportunity's program can replace its API key. Admins of the organization running the opportunity, or of a supervising organization, cannot.
- **BS-0406.** Given workers have joined an opportunity, the setup page still does not let anyone change its API key.
- **BS-0407.** On the Edit page, the API key list shows the opportunity's current key labelled "<masked key> (added by <name>)", followed by the admin's own keys on the opportunity's HQ server.
- **BS-0408.** A replacement API key must be one of the admin's own keys for the opportunity's HQ server. Any other key is refused with "Select one of your own API keys for this HQ server.".
- **BS-0409.** Before a new API key is saved on the Edit page, Connect asks CommCare HQ whether the key can fetch both the learn and deliver apps. If HQ refuses, the key is not saved and the field says "This API key cannot access the <learn or deliver> app on domain "<domain>".".
- **BS-0410.** Given CommCare HQ can't be reached, fails or doesn't answer while a new API key is checked, the key is not saved and the field says "Could not reach CommCare HQ to check this API key. Please try again.".
- **BS-0411.** The check that an API key can reach an opportunity's apps gives up after 50 seconds.
  - Superseded by: BS-0208 (PR 1745 lowered the limit to 25 seconds for the whole request)
- **BS-0412.** Connect asks CommCare HQ about an opportunity's API key only when the key or the apps differ from what is saved. Saving other changes on the Edit or setup page never calls HQ.
- **BS-0413.** On the opportunity setup page, before saving a new key or new apps, Connect checks with CommCare HQ that the key can fetch both chosen apps, and shows the same "cannot access" or "Could not reach CommCare HQ" error on the key field if not.
- **BS-0414.** Given the person who added an opportunity's API key is no longer in an organization that owns or funds its program and does not have all-organization access, the Edit page warns: "The API key on this opportunity was added by <name>, who can no longer manage the <program> program. Replace it with one of your own keys."
- **BS-0415.** Given a member's HQ API key is used by an opportunity in a program their organization owns or funds, when an admin removes them from that organization, the removal is refused unless the member stays in another organization that owns or funds that program.
- **BS-0416.** Archived opportunities never block a member's removal.
- **BS-0417.** A member with all-organization access (`ALL_ORG_ACCESS`) is never blocked from removal because of their API key.
- **BS-0418.** Membership of the organization running an opportunity, or of a supervising organization, does not count for the API key rule: removing a member from one of those is never blocked by their key, and staying in one of those does not prevent the block.
- **BS-0419.** The message refusing a removal says "<name> can't be removed because their HQ API key is used by these opportunities: <opportunities>. Replace the API key on each one first. Learn how to replace an API key.", with each opportunity linked to its Edit page and the last sentence linked to the help page on replacing API keys.
- **BS-0420.** Given an admin removes several members at once and any of them is blocked by their API key, nobody in the request is removed.
- **BS-0421.** Given an API key's owner has no name, the key list label, the "owner has left" warning and the removal message name them by their username.
- **BS-0422.** When a key fails to save in the "Create API Key" popup, the popup stays open and shows the error. When it saves, the popup closes and the new key appears in the API key list.
- **BS-0423.** On the Edit page, the "Create API Key" popup is fixed to the opportunity's HQ server, so a key can't be added there for another server.
- **BS-0424.** Given an admin picked a replacement key on the Edit page, when they add a new key through the popup and the key list reloads, their pick stays selected if it is still in the list.
- **BS-0425.** API keys are shown masked, with only their first and last four characters visible. Keys of 12 characters or fewer are hidden completely.
- **BS-0426.** The "Create API Key" popup closes when the user presses Escape.

---

### Stories from PR 1845

[Sources](#pr-1845)

- **BS-0427.** When an SMS status callback from Twilio arrives with no `MessageSid` or an empty one, Connect answers `400 Bad Request` and no invite is changed.

---

### Stories from PR 1804

[Sources](#pr-1804)

- **BS-0428.** For every `POST` to the form receiver, the system sends a `form_receiver.forms` count metric to Sentry.
- **BS-0429.** For every `POST` to the form receiver, the system sends a `form_receiver.processing_time` metric to Sentry: the milliseconds from Connect receiving the request to its transaction committing (or to the error).
- **BS-0430.** Given a form is processed, the system sends a `form_receiver.end_to_end_time` metric to Sentry: the milliseconds from HQ's `received_on` time to Connect's commit. Forms that were not processed send no end-to-end time.
- **BS-0431.** Each form receiver metric has an `outcome` attribute: `processed` (an active opportunity uses the app), `ignored` (answered 200, but no active opportunity uses the app), `duplicate` (a resent visit, module or inaccessibility request), `rejected` (a 4xx, including an invalid payload) or `error` (a 500).
- **BS-0432.** Each form receiver metric has an `app_type` attribute: `deliver`, `learn`, or `none` when the form was not processed.
- **BS-0433.** A form is recorded as `processed` only after its transaction commits, so a form whose transaction rolls back is never counted as processed.
- **BS-0434.** Given recording a form receiver metric fails, the response the receiver sends to HQ is unchanged, so HQ's retries are not affected.
- **BS-0435.** Given `SENTRY_DSN` is not set, the form receiver sends no metrics.

---

### Stories from PR 1649

[Sources](#pr-1649)

- **BS-0436.** The LLO Directory's Organizations tab has Countries and Regions columns, and no longer has an "Added" column.
- **BS-0437.** On the LLO Directory's Organizations tab, sorting by FLWs Managed puts organizations without a value last, in both ascending and descending order.
- **BS-0438.** The LLO Directory's Add Organization and Edit Organization forms have a "Test Organization?" field, so a user can mark an organization as a test organization when creating or editing it.
- **BS-0439.** On the LLO Directory's Organizations tab, test organizations are hidden by default, and switching on the Test toggle lists them.
- **BS-0440.** The organization count on the LLO Directory's Organizations tab leaves out test organizations.
- **BS-0441.** On the LLO Directory, the yes/no filters (such as Test) are shown as toggle switches.
- **BS-0442.** Given the LLO Directory's `test` URL parameter has any value other than `true` (for example `test=abc`), it is treated as off and test organizations are hidden.
- **BS-0443.** The LLO Directory's Contacts tab has a Status column, showing the status of the contact's organization, and an Active column.
- **BS-0444.** The LLO Directory shows "Point of Contact" in place of "POC" everywhere: the contacts table, the filter, the contact form and the export.
- **BS-0445.** On the LLO Directory's Contacts tab, contacts of test organizations are hidden by default, and switching on the Test toggle lists them.
- **BS-0446.** The contact count on the LLO Directory's Contacts tab and the contacts export follow the same rule: contacts of test organizations are left out unless the Test toggle is on.
- **BS-0447.** On the LLO Directory's Contacts tab, the export is a download icon that opens an export modal where the user picks CSV or Excel, as on the workers page.
- **BS-0448.** The LLO Directory's contacts export contains only the contacts that match the tab's current filters.
- **BS-0449.** Given an organization already has a Main Point of Contact, when a user adding or editing a different contact of that organization ticks "Main Point of Contact?", a warning under the field names the change, for example "Please note that this changes Umoja's point of contact from Grace Wanjiru to Peter Otieno."
- **BS-0450.** Given an organization has no Main Point of Contact, ticking "Main Point of Contact?" on one of its contacts shows no warning.
- **BS-0451.** Given a contact is their organization's Main Point of Contact, when a user archives them from the LLO Directory, the confirmation warns that the organization will have no Main Point of Contact, and the user can still archive them.

---

### Stories from PR 1832

[Sources](#pr-1832)

- **BS-0452.** Given a user enters a link that does not start with an accepted scheme in an organization profile link field, the error message lists every scheme the field accepts (`http://`, `https://`, `ftp://`, `ftps://`), not only `https://`.
- **BS-0453.** Given a tag field has tags and an entry that was typed but not yet turned into a tag, when the user selects all and cuts, the clipboard holds every entry, including the typed one.
- **BS-0454.** Given a tag field in the organization directory's add or edit modal has an invalid entry that was typed but not yet turned into a tag, when the user submits the form, it is not saved and the entry is marked invalid.
- **BS-0455.** The tag input's messages (such as "This field is required." and "Edit %s") can be translated.

---

### Stories from PR 1830

[Sources](#pr-1830)

- **BS-0456.** When a web container is stopped during a deploy, the web server receives the stop signal and finishes its in-flight requests before it exits, rather than being killed with them.
- **BS-0457.** When a Celery worker container is stopped during a deploy, the worker shuts down warm: the tasks it is running finish before it exits.

---

### Stories from PR 1747

[Sources](#pr-1747)

- **BS-0458.** On the Invite Connect Workers page, when a user types a phone number and presses Enter or comma, the number becomes a tag.
- **BS-0459.** When a user pastes several phone numbers into the Invite Connect Workers field, separated by commas or on separate lines, each number becomes its own tag.
- **BS-0460.** On the Invite Connect Workers page, a phone number tag that isn't a number with a "+" and country code (for example "0826419977") is shown in red.
- **BS-0461.** Given any phone number tag on the Invite Connect Workers page is invalid, the Submit button stays disabled until every invalid tag is fixed or removed.
- **BS-0462.** On the organization forms that take contact emails and EOI links, including the LLO Directory's add and edit organization form, each email address and each EOI link entered becomes its own tag.
- **BS-0463.** An email or EOI link tag that isn't valid is shown in red.
- **BS-0464.** A user can edit the text of a tag in place.
- **BS-0465.** A user can remove a tag.
- **BS-0466.** When a user enters an entry that is already a tag in the same field, the duplicate is dropped.
- **BS-0467.** In a tag field, Ctrl+A (Cmd+A on a Mac) selects all the tags.
- **BS-0468.** Given a user typed an entry into a tag field but did not press a separator key, when they submit the form, the entry is turned into a tag first, and if it is invalid the form is not submitted.
- **BS-0469.** The tag fields send the server the same data as the old text boxes, one entry per line, so the server checks and saves the entries as before.

---

### Stories from PR 1822

[Sources](#pr-1822)

- **BS-0470.** Given an earlier opportunity's payment units lost their deliver units because a later opportunity reused its deliver app (before PR 1771), after this change those payment units list their deliver units again.
- **BS-0471.** When the earlier opportunity's payment units get their deliver units back, the later opportunity's payment units keep the deliver units they had.
- **BS-0472.** Given an opportunity used a deliver unit that another opportunity owned (it had visits on it, flag or form-validation rules for it, or a payment unit that counted it), it gets its own copy of that unit, and its visits and verification rules move to the copy.
- **BS-0473.** A copied deliver unit keeps the original's app, slug, name, display name and whether it is optional.
- **BS-0474.** A copied deliver unit is put on the payment unit that its opportunity counted it under; failing that, on the payment unit that opportunity's completed work used for its visits on the unit; failing that, on no payment unit.
- **BS-0475.** Given an opportunity already has its own deliver unit with the same slug, that unit is used instead of making a copy.
- **BS-0476.** Deliver units that belong to no opportunity are deleted.
- **BS-0477.** Every deliver unit belongs to exactly one opportunity.
- **BS-0478.** When an opportunity needs a deliver unit it doesn't have yet (on Sync Deliver Units or when a form arrives), a new unit is created for it. A unit on the same app that belongs to no opportunity is never taken over.
- **BS-0479.** When a user adds a flag rule or a form-validation rule, the deliver units offered are only the opportunity's own units on its current deliver app.
- **BS-0480.** When a user edits an existing flag rule or form-validation rule, the rule's saved deliver units that belong to the opportunity stay among the choices, even if they are on the opportunity's previous deliver app, so saving the rule neither fails nor drops them. Units of other opportunities are never offered.
- **BS-0481.** Deleting an opportunity deletes its own deliver units and leaves the deliver units of other opportunities on the same app alone.

---

### Stories from PR 1778

[Sources](#pr-1778)

- **BS-0482.** The invoice PDF shows the main point of contact that the LLO Directory has for the organization the invoice is from (the organization running the invoice's opportunity).
- **BS-0483.** On the invoice PDF, the organization's details are in this order: the organization name, then "Contact person: <name>, <title>", then the organization's address, then the contact's email and phone separated by "·".
- **BS-0484.** Given the organization's main contact is archived, the invoice PDF shows no contact.
- **BS-0485.** Given the organization has no main contact in the LLO Directory, the contact lines are left off the invoice PDF.
- **BS-0486.** Given the organization has no address, the address is left off the invoice PDF.
- **BS-0487.** On the invoice PDF, the organization's office address keeps its line breaks instead of running onto one line.

---

### Stories from PR 1809

[Sources](#pr-1809)

- **BS-0488.** When a worker installs an opportunity's learn or deliver app from Connect, the install URL Connect gives no longer asks CommCare HQ for the latest version of the app (no `latest=true`), as before PR 1799.
  - Superseded by: BS-0194 (PR 1810 puts `latest=true` back)
- **BS-0489.** The `install_url` in the data export's opportunity data no longer asks CommCare HQ for the latest version of the app, the same as the mobile install URL.
  - Superseded by: BS-0195 (PR 1810 puts `latest=true` back)

---

### Stories from PR 1771

[Sources](#pr-1771)

- **BS-0490.** Given a new opportunity uses the deliver app of an earlier opportunity, when Sync Deliver Units runs for the new opportunity, it gets its own new deliver units instead of the earlier opportunity's.
- **BS-0491.** Given a new opportunity uses the deliver app of an earlier opportunity, when the first form for a deliver unit arrives for the new opportunity, a new deliver unit is created for it instead of the earlier opportunity's unit being used.
- **BS-0492.** Given a new opportunity reuses an earlier opportunity's deliver app and has no payment unit set up yet, when a form arrives for it, the visit is rejected with "Payment unit is not configured", as on a new app, instead of being checked against the earlier opportunity's payment unit.
- **BS-0493.** On the Add and Edit Payment Unit pages, the deliver units offered are only the opportunity's own units that none of its other payment units count.
- **BS-0494.** Through the automation API, a payment unit can only be given deliver units of its own opportunity.
- **BS-0495.** Given an opportunity reuses an earlier opportunity's deliver app, setting up its payment units leaves the earlier opportunity's payment units and their deliver units unchanged.
- **BS-0496.** Given an opportunity was running when this change was deployed, its forms keep using the same deliver units, with their visits and rules, so its visit limits and duplicate counts don't change.
- **BS-0497.** Given an opportunity has changed its deliver app, only the deliver units on its current deliver app are used for it; the old app's units are left out.
- **BS-0498.** An opportunity has at most one deliver unit per app and slug, so two forms that arrive at the same time for a new deliver unit don't create two units.
- **BS-0499.** Given a deliver unit on an opportunity's deliver app belongs to no opportunity (for example one created while this change was being deployed), when the opportunity next needs a unit with that slug, it takes over that one unit instead of creating another.
  - Superseded by: BS-0478 (PR 1822 stops taking over units with no opportunity)
- **BS-0500.** Given an existing flag rule or form-validation rule's deliver unit was given to another opportunity, when a user edits the rule, that unit stays among the choices, so saving the rule neither fails nor drops it.
  - Superseded by: BS-0480 (PR 1822 moves rules to their own opportunity's units and offers only those)

---

### Stories from PR 1806

[Sources](#pr-1806)

- **BS-0501.** On the Toggles & Switches page, each switch is shown as a toggle switch, and clicking it saves the change straight away.
- **BS-0502.** When a staff member flips a switch on the Toggles & Switches page, a message confirms it: "Switch '<name>' is now on." or "Switch '<name>' is now off."
- **BS-0503.** When a staff member saves a toggle on the Toggles & Switches page, the message "Toggle '<name>' saved." confirms it.
- **BS-0504.** Given a toggle fails to save on the Toggles & Switches page, an error message appears instead of the confirmation ("Toggle '<name>' was not saved. Please try again.").

---

### Stories from PR 1760

[Sources](#pr-1760)

- **BS-0505.** A work area becomes "Visited" once any worker has visited it, whether or not that worker is the one the area is assigned to now.
- **BS-0506.** A work area becomes "Expected visit count reached" once the approved visits from all workers who worked in it, added together, reach its target. For example, after a handoff the previous worker's approved visits still count.

---

### Stories from PR 1782

[Sources](#pr-1782)

- **BS-0507.** Given a program manager organization admin calls `POST /export/opportunity/<opp_id>/assigned_tasks/create/` with a `task_type_id`, a worker's `username` and a `due_date`, the task is assigned to that worker, the same as with the Create Task button.
- **BS-0508.** Given an API token without the `write` scope, a call to the assign-task endpoint is refused.
- **BS-0509.** Only a program manager organization admin, the same people who can use the Create Task button, can assign a task through the API. Other callers are refused.
- **BS-0510.** The assign-task endpoint checks its input the same way as the Create Task form, and refuses a request that the form would refuse.
- **BS-0511.** Given the task is already assigned to the worker, the assign-task endpoint answers 409.
- **BS-0512.** Given an OCS task is requested and the caller's OCS account is not connected or has expired, the assign-task endpoint answers 400.
- **BS-0513.** Given CommCare HQ or OCS fails while a task is being assigned through the API, the endpoint answers 502 and no task is assigned.
- **BS-0514.** The task-type export lists every task type of the opportunity's deliver app, including task types created before they were tied to an opportunity and task types created on other opportunities that share the deliver app.
- **BS-0515.** Each task type in the task-type export includes its `mode` (for example, relearn or OCS).

---

### Stories from PR 1781

[Sources](#pr-1781)

- **BS-0516.** Given an OAuth application that uses RS256, when it requests an OpenID Connect ID token, Connect issues one signed with its RSA key.
- **BS-0517.** Connect publishes the public key for its RS256 ID tokens at `/o/.well-known/jwks.json`, so clients can verify the tokens.
- **BS-0518.** Connect's ID tokens include the user's `name`, `email` and `username`, given the `openid` scope alone. The userinfo endpoint returns the same claims as before.
- **BS-0519.** Connect's OpenID Connect discovery document lists RS256 as a signing algorithm and lists the `name`, `email` and `username` claims under `claims_supported`.
- **BS-0520.** Given no RSA signing key is configured, an RS256 application that asks for an ID token gets an `invalid_scope` error, at both the authorize and the token endpoint.

---

### Stories from PR 1776

[Sources](#pr-1776)

- **BS-0521.** A form validation rule's question path can be written in the CommCare/XPath style, such as `/data/group/question` or `data/question`. It then checks that question in the submitted form.
- **BS-0522.** A form validation rule's question path can still be written as a JsonPath expression, such as `form.value` or `$.form.value`.
- **BS-0523.** When a user saves a form validation rule with a question path that can't be parsed, the form refuses it with an error on the question path.
- **BS-0524.** When a user saves a form validation rule with a question path that selects only the root of the form (such as `$` or `/`) and no question, the form refuses it with an error on the question path.
- **BS-0525.** Given a saved validation rule can't be evaluated because its question path is invalid, when a form is submitted, the submission is still accepted and the visit is flagged for review because of that rule.

---

### Stories from PR 1766

[Sources](#pr-1766)

- **BS-0526.** The program API's response for an opportunity always returns `"managed": true`, so existing clients that read it keep working.

---

### Stories from PR 1765

[Sources](#pr-1765)

- **BS-0527.** Given an OAuth application has no ID token signing algorithm, when it asks for the `openid` scope at `/o/authorize/`, the request is refused with an `invalid_scope` error and no authorization code is issued.
- **BS-0528.** Given an OAuth application has no ID token signing algorithm, when it exchanges an authorization code with the `openid` scope at `/o/token/`, it gets a 400 `invalid_scope` JSON error.
- **BS-0529.** Given an OAuth application has no ID token signing algorithm, a request that doesn't issue an ID token (such as the password grant with the `openid` scope, used for `/o/userinfo/`) still works.

---

### Stories from PR 1763

[Sources](#pr-1763)

- **BS-0530.** Given a payment unit has an optional deliver unit and a worker has submitted only the required one, that delivery is left out of the mobile app's delivery list (`delivery_progress`).
- **BS-0531.** When a worker has submitted a full set of deliver units for a delivery, the delivery appears in the mobile app's delivery list with the same status as on the web.
- **BS-0532.** A rejected delivery is shown in the mobile app's delivery list even if its set of deliver units is not complete.

---

### Stories from PR 1762

[Sources](#pr-1762)

- **BS-0533.** When a user assigns a task or edits its due date, the earliest due date allowed is today in the project's timezone (UTC), whatever the server's own clock is set to. An earlier date is refused with "Due date cannot be in the past."
- **BS-0534.** The due date picker's earliest date, when assigning a task or editing its due date, is the same "today" that the server checks against.

---

### Stories from PR 1756

[Sources](#pr-1756)

- **BS-0535.** A worker's Learn progress page shows the breadcrumbs Programs, the program's name, Opportunities, the opportunity's name, Connect Workers and the worker's name, starting with Programs like the other Connect Workers pages.
- **BS-0536.** On a worker's Learn progress page, the "Connect Workers" breadcrumb links back to the Learn tab.
- **BS-0537.** On a worker's Visits and Tasks pages, the "Connect Workers" breadcrumb links back to the Deliver tab.
- **BS-0538.** On the Connect Workers tab pages, the "Connect Workers" breadcrumb links to the Connect Workers tab.

---

### Stories from PR 1746

[Sources](#pr-1746)

- **BS-0539.** Given CommCare HQ refuses to create a worker's mobile worker (for example because the opportunity's API key lacks "Edit Mobile Workers") or can't be reached, when the worker starts learning, the app gets a 502 with the error code `FAILED_USER_CREATE`, the same as when claiming an opportunity.

---

### Stories from PR 1757

[Sources](#pr-1757)

- **BS-0540.** Given another active opportunity uses the same learn or deliver app, when an API caller sends `POST /api/opportunities/<opportunity_id>/activate/`, the API answers 400 with "Cannot reactivate opportunity with reused applications." and the opportunity stays inactive, as on the web form.
- **BS-0541.** Given an opportunity's learn and deliver apps are shared only with inactive opportunities, the activate API can activate it.

---

### Stories from PR 1758

[Sources](#pr-1758)

- **BS-0542.** Connect no longer has a completed work ("Payment Verification") export.
- **BS-0543.** Connect no longer has an import that sets the status of completed work.

---

### Stories from PR 1749

[Sources](#pr-1749)

- **BS-0544.** When Connect sends the inactive-worker reminders and the payment notifications, it asks ConnectID to queue the pushes (`"async": true` on `/messaging/send_bulk/`) instead of sending them all while Connect waits.
- **BS-0545.** Given a ConnectID version that ignores `async` and answers with results straight away, the bulk notifications are still sent.

---

### Stories from PR 1673

[Sources](#pr-1673)

- **BS-0546.** An active solicitation counts as closed from its exact application deadline, even before the hourly task has updated its stored status.
  - Superseded by: BS-0295 (PR 1831 closes a solicitation at the next run of the hourly task instead of at its deadline)
- **BS-0547.** Once an active solicitation's application deadline has passed, a program manager can't edit it: its edit pages return 404.
  - Superseded by: BS-0295 (PR 1831 closes a solicitation at the next run of the hourly task instead of at its deadline)
- **BS-0548.** Once an active solicitation's application deadline has passed, a program manager can't manage its invitations: the invitations page returns 404.
  - Superseded by: BS-0295 (PR 1831 closes a solicitation at the next run of the hourly task instead of at its deadline)
- **BS-0549.** On the solicitations list, a solicitation past its application deadline shows the Closed badge from the deadline on.
  - Superseded by: BS-0295 (PR 1831 closes a solicitation at the next run of the hourly task instead of at its deadline)
- **BS-0550.** On the solicitations list, a solicitation past its application deadline has no links to its edit and invitations pages.
  - Superseded by: BS-0295 (PR 1831 closes a solicitation at the next run of the hourly task instead of at its deadline)
- **BS-0551.** An hourly task sets the status of active solicitations whose application deadline has passed to Closed.
- **BS-0552.** The task that closes expired solicitations leaves draft and cancelled solicitations, and active ones whose deadline is still ahead, as they are.
- **BS-0553.** An application deadline is a whole hour: when a program manager picks a time with minutes, the minutes are reset to :00.

---

### Stories from PR 1711

[Sources](#pr-1711)

- **BS-0554.** On the weekly performance report, after a reviewer completes one worker's review, they can open the next worker's review without reloading the page.
- **BS-0555.** When a reviewer clicks Review on the weekly performance report, the button is disabled until the review popup has loaded.
- **BS-0556.** While a review is being saved, the popup's buttons are disabled, so it can't be submitted twice.
- **BS-0557.** While a review is being saved, the review popup can't be closed.
- **BS-0558.** Given a review fails to save, the popup shows an error and its buttons work again.
- **BS-0559.** When a reviewer goes back in the browser after changing the report's worker filter, they get the full report page, with its sidebar and breadcrumbs.

---

### Stories from PR 1628

[Sources](#pr-1628)

- **BS-0560.** The opportunity dashboard's "Verification" card is replaced by a "Delivery Allocation" card.
- **BS-0561.** The Delivery Allocation card shows completed deliveries against the number the budget funds across all workers, for example "578/1,000".
- **BS-0562.** Completed deliveries on the Delivery Allocation card are the approved, pending and rejected ones. Over-limit deliveries are not counted.
- **BS-0563.** The number of deliveries the budget funds is what workers who have claimed were allotted, manual adjustments included, plus a full allocation for each further worker the remaining budget can pay in full.
- **BS-0564.** The Delivery Allocation card shows how many deliveries remain in the total.
- **BS-0565.** The Delivery Allocation card shows the number of approved, pending and rejected deliveries, each with a text label and an icon.
- **BS-0566.** Given an opportunity has no pending deliveries, the Delivery Allocation card hides the pending count and keeps its height.
- **BS-0567.** The Delivery Allocation card has one bar for completed deliveries against the total, and one that splits completed deliveries into approved, pending and rejected.
- **BS-0568.** The Delivery Allocation card's header says how many active workers synced in the last 24 hours, for example "3 of 5 workers synced in the last 24 hours".
- **BS-0569.** A worker counts as active on the Delivery Allocation card when they have claimed the opportunity, are not suspended and their claim has not ended.
- **BS-0570.** A worker counts as synced on the Delivery Allocation card when the server received a delivery from them in the last 24 hours.
- **BS-0571.** A "Show Payment Units" button on the Delivery Allocation card opens a list of the payment units, which is closed by default, and "Hide Payment Units" closes it.
- **BS-0572.** Each payment unit on the Delivery Allocation card shows its completed deliveries against its own total, the deliveries remaining, and its approved, pending and rejected counts.
- **BS-0573.** The payment units' totals and status counts on the Delivery Allocation card add up to the card's own.
- **BS-0574.** Given the payment units fail to load on the Delivery Allocation card, the card says so and asks the user to refresh the page.
- **BS-0575.** Given a payment unit has a daily limit, the Delivery Allocation card shows a "Today (all workers)" bar with how much of the limit workers have used today, out of the daily limit times the number of active workers who can deliver that unit.
- **BS-0576.** A worker's use of a payment unit's daily limit is the higher of their visits today to their busiest required deliver unit and to their least busy optional one.
  - Superseded by: BS-0124 (PR 1871 counts only visits to required deliver units)
- **BS-0577.** Over-limit and trial visits don't count toward the "Today (all workers)" bar.
- **BS-0578.** The "Today (all workers)" bar uses the UTC date.
- **BS-0579.** When a payment unit's use today reaches its combined daily limit, its Today bar changes to the warning colour.
- **BS-0580.** When 10% or less of a delivery total remains, for the card or for a payment unit, a warning icon appears next to the remaining count.
- **BS-0581.** When a payment unit reaches its total, its remaining count is replaced by "Limit reached" with a warning icon, and the card itself doesn't switch to its warning state.
- **BS-0582.** When completed deliveries reach the opportunity's total, the Delivery Allocation card changes to the warning colour and says "Total limit reached" and "Total delivery limit reached."
- **BS-0583.** When completed deliveries go past a total, the actual numbers are shown (for example "1,050/1,000") and never a negative number remaining.
- **BS-0584.** The Payments to Connect Workers card shows earned pay against the opportunity's budget as one bar with two parts, worker pay and org pay, and gives both amounts and the budget as text.
- **BS-0585.** The earned percentage on the Payments to Connect Workers card is worker pay plus org pay, divided by the budget.
- **BS-0586.** Given an opportunity has no org pay, the Payments to Connect Workers card shows only worker pay.
- **BS-0587.** The Payments to Connect Workers card shows what has been paid against what workers earned, leaving out org pay.
- **BS-0588.** The worker pay on the Payments to Connect Workers card is the same amount as on the Worker Payments card.
- **BS-0589.** Given earned pay is more than the budget, the Payments to Connect Workers card says by how much it is over budget.
- **BS-0590.** Percentages on the Payments to Connect Workers card can go above 100%, while the bars stop at full.
- **BS-0591.** Given an opportunity has no budget, the dashboard cards show "--" in place of the total and the earned percentage.
- **BS-0592.** "Max Connect Workers" on the opportunity dashboard counts the workers who have claimed plus the workers the remaining budget can still pay in full.
- **BS-0593.** Once an opportunity has ended, Max Connect Workers and Max Service Deliveries on the dashboard count only the workers who have claimed.
- **BS-0594.** Given an opportunity's payment units cost nothing and it hasn't ended, the dashboard shows "Unlimited" for Max Connect Workers and Max Service Deliveries.
- **BS-0595.** Given an opportunity's payment units cost nothing, "Max Connect Workers" on the finalize page starts out empty.
- **BS-0596.** A payment unit with no total visit limit adds nothing to the budget a worker needs, so workers can claim an opportunity that has one.

---

### Stories from PR 1732

[Sources](#pr-1732)

- **BS-0597.** On the Deliver tab, a worker's payment unit rows always appear in the order the payment units were created.
- **BS-0598.** In the deliver status export, each worker's rows are in the order the payment units were created.

---

### Stories from PR 1654

[Sources](#pr-1654)

- **BS-0599.** Given the program ID in the URL of the page for creating or editing a program's opportunity is not a valid ID, the user is sent to the Programs page with the message "Program not found.", as for a program that doesn't exist.

---

### Stories from PR 1714

[Sources](#pr-1714)

- **BS-0600.** When the invoice line items download is requested with a malformed `start_date` or `end_date` (for example `2026-11-02/`), it answers 400 with "Invalid date format. Use YYYY-MM-DD."

---

### Stories from PR 1682

[Sources](#pr-1682)

- **BS-0601.** Each deploy to staging or production through the Deploy workflow is recorded as a GitHub deployment for that environment, naming the commit that was deployed and linking to the run and the site.
- **BS-0602.** A deploy's GitHub deployment record is in progress while the deploy runs, then success or failure, or error if the deploy was cancelled or never got to deploying.
- **BS-0603.** Given the GitHub deployment record can't be created or updated, the deploy carries on.
- **BS-0604.** When a staging deploy succeeds, earlier staging deployment records are marked inactive.

---

### Stories from PR 1702

[Sources](#pr-1702)

- **BS-0605.** On the Add visits page's Existing Connect Workers tab, the validation messages can be translated.
- **BS-0606.** On the Add visits page's Existing Connect Workers tab, the summary in the confirmation popup can be translated.
- **BS-0607.** On the Add visits page's Existing Connect Workers tab, the "select all" checkbox shows as checked when all workers are selected.

---

### Stories from PR 1701

[Sources](#pr-1701)

- **BS-0608.** When a user sets up an opportunity, the HQ API key must be one of their own keys on the selected HQ server. Any other key is refused with "Select one of your own API keys for this HQ server."
- **BS-0609.** Given an opportunity already has an HQ API key, a user can save its setup page with that key, even if it belongs to a colleague, as long as the HQ server stays the same.
- **BS-0610.** An HQ API key that an opportunity uses can't be deleted along with its owner: deleting the user is refused until the key is replaced.
- **BS-0611.** When an opportunity's HQ API key changes, the change is recorded in the audit history and shown in the Django admin.

---

### Stories from PR 1685

[Sources](#pr-1685)

- **BS-0612.** An API or form request body of up to 10 MB is accepted; a larger one is refused with a 400.
- **BS-0613.** Given a request sends a list of items (a work area bulk update, or `payment_units` in the automation API), when some are invalid, the 400 response gives the errors as a list, as before.

---

### Stories from PR 1703

[Sources](#pr-1703)

- **BS-0614.** Every Monday, Wednesday and Friday at 12:00 UTC, production is deployed automatically from `main` when `main` has changed since the latest release and CI passed on its latest commit.
- **BS-0615.** Given `main` is already released, the scheduled deploy is skipped with an info message in the production deploy channel.
- **BS-0616.** Given CI is still running on `main`'s latest commit at the scheduled time, the scheduled deploy waits up to 20 minutes for it to finish.
- **BS-0617.** Given CI failed on `main`'s latest commit, hasn't run on it or is still running after the wait, the scheduled deploy is skipped with a warning in the production deploy channel.
- **BS-0618.** Given the latest release isn't in `main`'s history, the scheduled deploy is skipped with a warning.
- **BS-0619.** A scheduled deploy and a manual production deploy never run at the same time: the later one waits.
- **BS-0620.** A scheduled deploy ships the commit that was checked, so anything merged while it runs waits for the next one.
- **BS-0621.** When a failed scheduled deploy is re-run, it refuses to deploy a commit that isn't ahead of the latest release, so it can't roll production back.
- **BS-0622.** Turning off the scheduled deploy workflow in GitHub stops scheduled deploys and leaves manual deploys working.
- **BS-0623.** CI runs on commits and PRs that change only `docs/`.

---

### Stories from PR 1700

[Sources](#pr-1700)

- **BS-0624.** Only program managers of an opportunity can open its Edit Opportunity page. Users of the organization running the opportunity get a 404.
- **BS-0625.** Only program managers of an opportunity can add or edit its payment units. Users of the organization running the opportunity get a 404 on those pages.
- **BS-0626.** Only program managers of an opportunity can open its verification flags page. Users of the organization running the opportunity get a 404.
- **BS-0627.** A member of the program's organization who is not an admin gets a 404 on the Edit Opportunity, payment unit and verification flags pages.

---

### Stories from PR 1645

[Sources](#pr-1645)

- **BS-0628.** When a program manager adds or edits a payment unit, they can give it an optional display name for workers of at most 30 characters.
- **BS-0629.** When a program manager adds or edits a payment unit, they can give each deliver unit they tick an optional display name for workers of at most 30 characters.
- **BS-0630.** When a program manager saves a payment unit, the deliver units that aren't ticked keep the display names they had.
- **BS-0631.** Web pages and reports keep showing the internal names of payment units and deliver units, not their display names.
- **BS-0632.** The mobile API's opportunity data gives each payment unit's `display_name`. It is an empty string when none is set, and the app then shows the payment unit's name.
- **BS-0633.** The data export's opportunity data lists the opportunity's payment units, each with its `display_name`.
- **BS-0634.** Syncing deliver units from CommCare HQ never overwrites a deliver unit's display name.
- **BS-0635.** A later opportunity that reuses a deliver unit starts with the display name the unit already has.
  - Superseded by: BS-0490 (PR 1771 gives a new opportunity its own new deliver units)
- **BS-0636.** When a program manager ticks the same deliver unit as both required and optional, the payment unit form refuses it with "A deliver unit cannot be both required and optional."
- **BS-0637.** When a program manager adds a payment unit and ticks a deliver unit that belongs to an inactive opportunity, the deliver unit moves to the new payment unit, as it does when editing one.
  - Superseded by: BS-0493 (PR 1771 offers only the opportunity's own deliver units)
- **BS-0638.** The payment unit form is titled "Add Payment Unit" when adding one and "Edit Payment Unit" when editing one.

---

### Stories from PR 1662

[Sources](#pr-1662)

- **BS-0639.** A program manager can upload work areas to an opportunity that already has some.
- **BS-0640.** The microplanning page's upload button and popup say "Upload Work Areas" when the opportunity has no work areas and "Add Work Areas" once it has some.
- **BS-0641.** When work areas are added to an opportunity, its existing work areas, their assignments and their visits stay as they were.
- **BS-0642.** Work areas added by an upload start unassigned.
- **BS-0643.** When an upload adds work areas to an existing group, the group's centre point is updated.
- **BS-0644.** When adding work areas moves an existing group's centre point (by upload or through the API), Connect updates `wag_centroid` on the CommCare HQ cases of that group's assigned work areas, so workers see the new centre point after their next sync.
- **BS-0645.** The centre point update changes only `wag_centroid` on the HQ cases; their other properties stay as they are.
- **BS-0646.** Given CommCare HQ is down, fails or is rate limiting when group centre points are sent, the update is tried again up to 5 times, waiting longer each time.
- **BS-0647.** Given CommCare HQ rejects a group centre point update (a 4xx answer other than 429), the update is logged and not sent again.
- **BS-0648.** Given an opportunity has no HQ API key, HQ server or deliver app, the group centre point update is logged and skipped.
- **BS-0649.** Given the group centre points can't be sent to CommCare HQ, the work area upload still succeeds.
- **BS-0650.** Given two work area uploads for the same opportunity are sent at the same moment, only one starts; the other is told an import is already in progress.
- **BS-0651.** When a work area upload has ended or couldn't be started, the next upload can start straight away.

---

### Stories from PR 1681

[Sources](#pr-1681)

- **BS-0652.** On the microplanning map, the Search Work Areas dropdown lists every work area, group and implementation area, so each can be reached by scrolling as well as by typing its name.

---

### Stories from PR 1679

[Sources](#pr-1679)

- **BS-0653.** `/up` answers 200 whenever Connect is serving requests, without a token and without checking the database or any other service.
- **BS-0654.** `/export/up` gives the same answer as `/up`, so a monitor can check the servers that handle `/export/`.
- **BS-0655.** `/status/` checks every configured database, the cache and the Redis broker, and answers 500 when one of them fails.
- **BS-0656.** `/status/celery/` checks that a Celery worker answers and that every queue has a worker, and answers 500 when that is not so.
- **BS-0657.** `/status/` does not fail because Celery workers are down.
- **BS-0658.** Given health check tokens are set, `/status/` pages accept a token as `Authorization: Bearer` or as `?token=`.
- **BS-0659.** Given health check tokens are set, a request to a `/status/` page with a missing or wrong token gets a 404.
- **BS-0660.** Given no health check tokens are set, the `/status/` pages are open to anyone.
- **BS-0661.** A deploy checks that a new container is healthy through `/up`, not the marketing home page.
- **BS-0662.** Requests to the health check pages are never traced in Sentry.

---

### Stories from PR 1642

[Sources](#pr-1642)

- **BS-0663.** On the 1st of each month at 02:00 UTC, the previous month's platform-wide Delivery Stats row is emailed as a CSV to the recipients on the list.
- **BS-0664.** Recipients of the monthly Delivery Stats email are in bcc, so they don't see each other's addresses.
- **BS-0665.** The Internal Features page has a "Delivery Stats Monthly Export" card, where users with access to KPI reports can add and remove recipients.
- **BS-0666.** Only an active user with access to KPI reports can be added as a recipient of the monthly Delivery Stats email.
- **BS-0667.** Given a recipient has lost access to KPI reports, is inactive or has no email address, they don't get the monthly Delivery Stats email and are marked "Won't receive" on the list.
- **BS-0668.** Given the monthly Delivery Stats email has no eligible recipients, no email is sent.
- **BS-0669.** When a user clicks "Export (current)" on the Delivery Stats page, a CSV of the report with the page's current filters is emailed to that user only.
- **BS-0670.** When a user clicks "Export (monthly)" on the Delivery Stats page, last month's platform-wide CSV is emailed to that user only.
- **BS-0671.** The numbers in the emailed Delivery Stats CSV are the same as on the Delivery Stats page.
- **BS-0672.** Given ConnectID can't be reached while a Delivery Stats export is being built, the export is tried again instead of being dropped.

---

### Stories from PR 1622

[Sources](#pr-1622)

- **BS-0673.** The Internal Features page has a Delivery Types card, only for users with the organization management settings permission, that opens a list where they can add, edit and delete delivery types.
- **BS-0674.** A user without the organization management settings permission gets a 403 on the Delivery Types pages.
- **BS-0675.** When a user adds a delivery type, the slug is filled in from the name as they type, and they can change it.
- **BS-0676.** Given a user adds a delivery type and leaves the slug blank, the slug is made from the name.
- **BS-0677.** Once a delivery type has been created, its slug can't be changed.
- **BS-0678.** A delivery type with the same name or slug as another one is refused.
- **BS-0679.** A delivery type with an invalid slug is refused: only lowercase letters, numbers, hyphens and underscores are allowed.
- **BS-0680.** When a user deletes a delivery type, they are first asked to confirm.
- **BS-0681.** A delivery type that an opportunity, program, solicitation or worker credential uses can't be deleted: its Delete button is disabled, and the server refuses the delete.

---

### Stories from PR 1613

[Sources](#pr-1613)

- **BS-0682.** The Internal Features page has a Primary Sectors card, only for users with the organization management settings permission, that opens a list where they can add, edit and delete primary sectors.
- **BS-0683.** A user without the organization management settings permission gets a 403 on the Primary Sectors pages.
- **BS-0684.** When a user adds a primary sector, the slug is filled in from the name as they type, and they can change it.
- **BS-0685.** Given a user adds a primary sector and leaves the slug blank, the slug is made from the name.
- **BS-0686.** Once a primary sector has been created, its slug can't be changed.
- **BS-0687.** A primary sector with the same name or slug as another one is refused.
- **BS-0688.** A primary sector with an invalid slug is refused: only lowercase letters, numbers, hyphens and underscores are allowed.
- **BS-0689.** When a user deletes a primary sector, they are first asked to confirm.
- **BS-0690.** A primary sector that an organization uses can't be deleted: its Delete button is disabled, and the server refuses the delete.
- **BS-0691.** The Primary Sectors list can be sorted by name, slug and number of organizations.

---

### Stories from PR 1512

[Sources](#pr-1512)

- **BS-0692.** Given an opportunity's setup isn't complete (for example it has no end date, budget, start date or payment unit limit), when an API caller invites workers to it, the request is refused with "Please finish setting up the opportunity before inviting users." and nobody is invited.
- **BS-0693.** Given an opportunity's setup isn't complete, invites from any route (the API, the invite page or the edit page) give no worker access to it.
- **BS-0694.** Given an opportunity's setup isn't complete, when a user resends invites, they are sent to the opportunity's page with "Please finish setting up the opportunity before resending invites." and no invite is sent.
- **BS-0695.** Given an opportunity's setup isn't complete, when an API caller tries to activate it, the API refuses with "Opportunity setup is not complete and cannot be activated."

---

### Stories from PR 1670

[Sources](#pr-1670)

- **BS-0696.** The limits on how often one client can sign up, log in or ask for a password reset count each visitor separately, by their own IP address, not all visitors together.
- **BS-0697.** Given the configured number of proxies is higher than the number a request came through, login and signup still work, and the problem is reported to Sentry.
- **BS-0698.** When a signup fills in the hidden trap field that people don't see, it gets the usual "verification sent" page, but no account is created and no email is sent.
- **BS-0699.** When someone asks for a password reset for an address that has no account, no email is sent.
- **BS-0700.** An address gets at most 3 password reset emails an hour.
- **BS-0701.** An address gets at most 10 account emails a day, counting confirmation, "account already exists" and password reset emails together.
- **BS-0702.** Gmail addresses that reach the same inbox (with dots, a `+tag` or googlemail.com) share one daily limit on account emails.
- **BS-0703.** When an account email is held back because of the daily limit, the person who asked for it is not told, and links sent earlier stay valid.
- **BS-0704.** An account email that fails to send doesn't count toward the address's daily limit.
- **BS-0705.** The daily limit on account emails doesn't apply to emails sent outside a web request, such as from a command or background task.
- **BS-0706.** When a visitor is refused for making too many requests, they see a "Too Many Requests" page in Connect's own style.

---

### Stories from PR 1674

[Sources](#pr-1674)

- **BS-0707.** An SMS that Connect sends to a Somalia (+252) number, such as an invite, has "ConnectID" as its sender.

---

## Sources

### PR 1943

feat(microplanning): API to turn microplanning on or off for an opportunity

- PR: https://github.com/dimagi/commcare-connect/pull/1943 (merged 2026-12-16)
- Ticket: https://dimagi.atlassian.net/browse/CI-1093
- Related, not yet built: https://dimagi.atlassian.net/browse/CI-1101 (the UI toggle)

Stories: [BS-0001 to BS-0013](#stories-from-pr-1943)

### PR 1944

Fix flaky test

- PR: https://github.com/dimagi/commcare-connect/pull/1944 (merged 2026-12-16)

Stories: none. The PR only changes a test (`utils/tests/test_commcarehq_api.py`) that hung locally. No behaviour changed.

### PR 1945

fix: add label for form_json_rule_invalid flag

- PR: https://github.com/dimagi/commcare-connect/pull/1945 (merged 2026-12-16)
- Ticket: none linked
- Doc it names: https://dimagi.atlassian.net/wiki/spaces/connectpublic/pages/3427762331/Verification+Rules+previously+Verification+Flags

Stories: [BS-0014](#stories-from-pr-1945)

Not recorded:

- That a visit is flagged at all when its validation rule's question path can't be parsed, and can be rejected automatically. The PR says this was left for later as a product decision, so it is current behaviour, not confirmed intent.

### PR 1942

feat: weekly solicitation application digest

- PR: https://github.com/dimagi/commcare-connect/pull/1942 (merged 2026-12-17)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-2630
- Spec the ticket links: https://github.com/dimagi/commcare-connect/pull/1263 (`docs/superpowers/specs/2026-06-09-solicitations-design.md`, closed, not merged)

Stories: [BS-0015 to BS-0025](#stories-from-pr-1942)

Not recorded:

- The ticket and spec asked for the count of applications pending review (and possibly drafts) and the scores of scored applications. An earlier version of the PR had them; they were removed after review to keep the email short. A reviewer suggested checking the final content with product, since the ticket asks for scores.
- The ticket asked for a per-organization flag (the `WEEKLY_PERFORMANCE_REPORT` pattern). The PR dropped it: only the `solicitations` switch controls the digest.
- With no record of the last send, a late run can list an application in two digests or in none. The PR states this as a known limit, not as intended behaviour.
- A review bot noted that an admin whose account is deactivated but who keeps the admin membership still gets the digest. Nobody confirmed whether that is intended.
- Nothing in the app moves applications to `submitted` yet, so the digest is empty in practice until the applicant submission flow lands.

### PR 1934

feat: email PMs when an invoice is submitted for their review

- PR: https://github.com/dimagi/commcare-connect/pull/1934 (merged 2026-12-16)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-3140
- Doc it names: https://dimagi.atlassian.net/wiki/spaces/connectpublic/pages/3146940891/Record+and+Track+Your+Invoice+in+Connect

Stories: [BS-0026 to BS-0031](#stories-from-pr-1934)

Not recorded:

- That nothing is sent and the task only logs when the PM organization has no members with an email address. The PR mentions it as a safety note, not as intended behaviour anyone sees.
- An API endpoint for changing invoice status (ADR-0016). The PR says it doesn't exist yet and belongs in a later PR.

### PR 1941

ci: label PRs whose code is deployed to staging

- PR: https://github.com/dimagi/commcare-connect/pull/1941 (merged 2026-12-15)
- Ticket: none linked

Stories: none. A CI workflow that labels PRs on GitHub. It changes nothing in the deployed application.

### PR 1939

Followup fix: put the wrapping date headers comment back on its constant

- PR: https://github.com/dimagi/commcare-connect/pull/1939 (merged 2026-12-15)
- Ticket: none linked

Stories: none. The PR moves a code comment. No behaviour changed.

### PR 1812

Add solicitations to LLO Directory

- PR: https://github.com/dimagi/commcare-connect/pull/1812 (merged 2026-12-15)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-2944
- Docs named in the PR: https://dimagi.atlassian.net/wiki/spaces/connect/pages/4512546818/LLO+Directory, https://dimagi.atlassian.net/wiki/spaces/connect/pages/3404070925/Internal+Permissions

Stories: [BS-0032 to BS-0044](#stories-from-pr-1812)

Not recorded:

- Which filters the tab has. The ticket asks for "reasonable filters" and the PR mentions filters without naming them; organization, type and status appear only in the code.
- Which row actions each status offers, apart from Invitations on scheduled solicitations. The PR says the per-status actions are tested but not which they are.
- A reviewer (snopoke) asked whether the wider permission could be replaced by hiding the UI for users without the usual permissions. The author kept the wider access as intended; the stories record that.

### PR 1933

chore(ci): fix zizmor findings in staging rebuild workflows

- PR: https://github.com/dimagi/commcare-connect/pull/1933 (merged 2026-12-14)
- Ticket: none linked

Stories: none. The PR only changes CI workflows (lint findings).

### PR 1897

feat: send messages to workers through the API (CI-1085)

- PR: https://github.com/dimagi/commcare-connect/pull/1897 (merged 2026-12-14)
- Ticket: https://dimagi.atlassian.net/browse/CI-1085
- Docs named: https://dimagi.atlassian.net/wiki/spaces/connectpublic/pages/3146908031/Push+Notifications, ADR-0015, ADR-0016

Stories: [BS-0045 to BS-0053](#stories-from-pr-1897)

Not recorded:

- Whether suspended workers who accepted the opportunity can be messaged. Only the author's reply about a function name says the recipients are "accepted workers, suspended or not"; no source states it as intended.
- The page's checkboxes sending usernames instead of user IDs. This changes what the page posts, not what an admin sees.

### PR 1902

fix(opportunity): require a reason when rejecting visits by import (CI-1070)

- PR: https://github.com/dimagi/commcare-connect/pull/1902 (merged 2026-12-14)
- Ticket: https://dimagi.atlassian.net/browse/CI-1070
- Related: https://github.com/dimagi/commcare-connect/pull/1896 (the same rule on the visit page)

Stories: [BS-0054 to BS-0068](#stories-from-pr-1902)

Not recorded:

- The saved upload file names now hold a timestamp. This is internal storage naming, not behaviour anyone sees.
- The Confluence pages "Verify and Approve Visits in Bulk" and "Connect Workers Report" are listed as out of date and not updated yet.

### PR 1716

feat: rebuild and deploy staging automatically, add inv staging-add

- PR: https://github.com/dimagi/commcare-connect/pull/1716 (merged 2026-12-14)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-2910

Stories: none. Developer tooling and CI for rebuilding staging. The PR says there is no user-facing change.

### PR 1899

feat: remember the organization a user is working in

- PR: https://github.com/dimagi/commcare-connect/pull/1899 (merged 2026-12-11)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-3171
- Doc named: https://dimagi.atlassian.net/wiki/spaces/connectpublic/pages/3418325269/Creating+a+new+Workspace (needs an edit for the picker)

Stories: [BS-0069 to BS-0077](#stories-from-pr-1899)

Not recorded:

- That organizations a staff member opens without being a member are not remembered. Only a code comment and a test say so.
- Which organization a page without one in its URL uses once the user has left the remembered organization (the oldest membership). Only a test shows it.
- The picker's help text saying the user can switch later from the menu at the top of each page. It is only in the code.

### PR 1888

feat(microplanning): shared reassignment checks and notifications

- PR: https://github.com/dimagi/commcare-connect/pull/1888 (merged 2026-12-10)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-2958 (epic CCCT-2931)
- Spec: https://github.com/dimagi/commcare-connect/pull/1590 (work area reassignment design, CCCT-2748; spec PR closed, not merged)
- Doc named: https://dimagi.atlassian.net/wiki/spaces/connectpublic/pages/3952410638/Microplanning+Setup (not updated yet)

Stories: [BS-0078 to BS-0088](#stories-from-pr-1888)

Not recorded:

- Making blocked areas unselectable on the map. Left for CCC-494.
- The spec's other goals (counting visits from every worker, flagging visits from unassigned workers, assignment history, the work area on the visit export and API, inaccessibility review changes). They belong to other tickets in the spec's breakdown, not this PR.
- The push title: the ticket and spec say "Work areas reassigned"; review changed it to "Work Areas Reassigned" to match the assignment push. The story uses the shipped title.
- A "Work Areas Reassigned" push lost if it reaches a worker not yet restarted during a rolling deploy. A deployment note, not intended behaviour.
- That excluding an area waits for an assignment of the same area in progress. The commit describes row locking; no source states what a user should see.

### PR 1914

Revert "revert: remove visit date index migration from #1901"

- PR: https://github.com/dimagi/commcare-connect/pull/1914 (merged 2026-12-10)
- Ticket: none linked

Stories: none. The PR reverts #1910, so #1901's index and query are back in place. #1901 changed only performance and has no stories.

### PR 1877

feat(program): create learn-less opportunities through the automation API

- PR: https://github.com/dimagi/commcare-connect/pull/1877 (merged 2026-12-10)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-3098
- Spec: https://github.com/dimagi/commcare-connect/blob/main/docs/design/2026-11-17-optional-learn-apps.md ("URLs and endpoints"; proposed in https://github.com/dimagi/commcare-connect/pull/1767)

Stories: [BS-0089 to BS-0095](#stories-from-pr-1877)

Not recorded:

- Which level the flag is checked at. The ticket and the spec say a request without a Learn app is refused unless the flag is on "for the program". The PR checks the flag for the program manager's organization and the calling user only, and says `Flag.is_active` doesn't check the program. The stories record what the PR states.
- The ticket says the data export list shows that learn-less opportunities have no Learn app. The PR says the list endpoint has no `learn_app` field, as the spec says, so its rows don't show it.
- The Confluence pages "Managing API keys for an Opportunity" and "Pulling Data from Connect: A Guide for Data Engineers" may be out of date for pilot programs; the PR leaves them until the feature rolls out beyond the pilot.

### PR 1912

Proposal: run migrations once per deploy in a Kamal pre-deploy hook

- PR: https://github.com/dimagi/commcare-connect/pull/1912 (merged 2026-12-10)
- Ticket: none linked

Stories: [BS-0096 to BS-0099](#stories-from-pr-1912)

Not recorded:

- That `kamal deploy --skip-hooks` runs no migrations, and that old images still migrate when they boot. The PR lists these as known edge cases, not as intended behaviour.
- That a rollback also runs the hook. The PR says this comes from the Kamal source, not a stated intent.

### PR 1661

Add pay rate history for payment units (CCCT-3013)

- PR: https://github.com/dimagi/commcare-connect/pull/1661 (merged 2026-12-10)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-3013
- Spec it names: https://github.com/dimagi/commcare-connect/blob/cb8e7c582b3dcb370e76d24f4af3917ef8166471/docs/specs/payment-rate-change.md (Scheduled Pay Rate Changes, from #1586)
- Design doc it names (not read): https://docs.google.com/document/d/16RgaTroDZc36ZnoAnqMhkt7uL41aj-VUq_pz50GVxeU

Stories: [BS-0100 to BS-0108](#stories-from-pr-1661)

Not recorded:

- Anything that reads pay rates: pay, invoices and budgets still use the payment unit's own pay. The PR says later tickets switch them over.
- Scheduled pay rate changes, cancelling a rate and notifying workers (CCCT-3018, CCCT-3019). The spec describes them; this PR only adds the history.
- The spec's rule that a unit's Initial Rate moves with the unit's or opportunity's start date. The PR dates the Initial Rate on the day the unit is created instead, after a later team discussion, and does not say the date moves.
- Whether `backfill_pay_rates` also corrects rates whose unit's pay was edited during the deploy. The PR's deployment note only says the second check is "NO LONGER applicable as backfill command support updates as well", and a review reply says the command copies the unit's current pay, so the intended behaviour is unclear.
- Removing the payment unit's `amount` and `org_amount` fields. Planned in CCCT-3022.

### PR 1910

revert: remove visit date index migration from #1901

- PR: https://github.com/dimagi/commcare-connect/pull/1910 (merged 2026-12-09)
- Ticket: none linked

Stories: none. The PR reverts #1901 so a failed production deploy could be fixed, and was itself reverted by #1914. #1901 changed only performance.

Not recorded:

- That the index should come back with a migration that is safe when several web hosts run it at once, under a new index name. The PR leaves this for later; #1914 re-applied #1901 unchanged apart from renumbering the migration.

### PR 1908

docs: tighten jscpd guidance and ignore Django boilerplate

- PR: https://github.com/dimagi/commcare-connect/pull/1908 (merged 2026-12-09)
- Ticket: none linked

Stories: none. The PR only changes contributor guidance and the duplicate-code checker's config.

### PR 1895

fix(opportunity): make read-only invoice fields look disabled

- PR: https://github.com/dimagi/commcare-connect/pull/1895 (merged 2026-12-09)
- Ticket: none linked

Stories: [BS-0109 to BS-0113](#stories-from-pr-1895)

### PR 1891

Alert when a periodic task fails, runs too long or doesn't run

- PR: https://github.com/dimagi/commcare-connect/pull/1891 (merged 2026-12-09)
- Ticket: none linked

Stories: [BS-0114 to BS-0119](#stories-from-pr-1891)

Not recorded:

- That Crons issues reach Slack. The PR lists it as a deployment check against existing Sentry alert rules, not something this PR does.
- Each monitor's check-in margin and maximum runtime. Sentry's defaults apply and are to be reviewed after the first runs.
- Monitoring ConnectID's scheduled tasks. A reviewer suggested it; nothing was decided.

### PR 1871

feat(form_receiver): exempt optional deliver units from visit limits

- PR: https://github.com/dimagi/commcare-connect/pull/1871 (merged 2026-12-09)
- Ticket: https://dimagi.atlassian.net/browse/CI-1041 (decision in comments 497789, 499117, 499397 and 499794)
- QA: https://dimagi.atlassian.net/browse/QA-8741

Stories: [BS-0120 to BS-0127](#stories-from-pr-1871)

Not recorded:

- Whether the mobile app enforces `max_daily` and `max_total` on the device and still counts optional visits there. The PR says this is still to be checked with the mobile team.
- Correcting visits that were marked over limit under the old rule. The ticket agrees not to do it in this rollout and says it could be done later with a one-off script.
- The Confluence pages "How Limits Work on Connect" and "Payment Units" are listed as needing an edit.

### PR 1906

fix: limit solicitation management to PM orgs and split solicitation views

- PR: https://github.com/dimagi/commcare-connect/pull/1906 (merged 2026-12-09)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-2620 (the PR is "part of" it; the ticket is the applicant "Apply" flow and doesn't describe these changes)
- Related: https://github.com/dimagi/commcare-connect/pull/1882 (the PR takes its refactor and fixes)

Stories: [BS-0128 to BS-0133](#stories-from-pr-1906)

Not recorded:

- The fix that URL-encodes the solicitation parameter in the responses link. The PR doesn't say what was wrong with the link or what it now does differently.
- Where the user lands after creating an organization without a usable `?next=`. The PR doesn't say; only the tests show the opportunity list.
- Splitting `solicitation/views.py` into a package moves code without changing behaviour.

### PR 1898

Apply product feedback to solicitation applications and row menu

- PR: https://github.com/dimagi/commcare-connect/pull/1898 (merged 2026-12-09)
- Ticket: none linked

Stories: [BS-0134 to BS-0140](#stories-from-pr-1898)

Not recorded:

- The order among applications that are not under review, and among those under review. The code orders by newest submission, but no source says so.
- The new wording of the scheduled-solicitation banner and its "Move back to draft" button. The commit only says it was clarified; the wording is in the diff and screenshots, not stated as intent.
- That the reject button in the bulk toolbar stays red. This is a detail of how the confirmation is built.

### PR 1872

feat(opportunity): create and edit opportunities without a Learn app

- PR: https://github.com/dimagi/commcare-connect/pull/1872 (merged 2026-12-08)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-3097
- Spec: https://github.com/dimagi/commcare-connect/blob/main/docs/design/2026-11-17-optional-learn-apps.md ("Creating an opportunity without a Learn app"; proposed in https://github.com/dimagi/commcare-connect/pull/1767)

Stories: [BS-0141 to BS-0153](#stories-from-pr-1872)

Not recorded:

- Mobile and API handling of learn-less opportunities. The PR says it is out of scope: the mobile and data export APIs return `learn_app: null`, and "Start learning" (`start_learn_app`) answers 500 for them. The flag should only be turned on for organizations that won't invite workers yet.
- The worker-joins check narrows but doesn't close the race between the form's check and the save; a lock shared with the invite path is left to its own ticket.
- The spec says the toggle is on by default and that the edit page's Learn Level field is "disabled and set to None"; the PR's commit says the field is hidden. The stories record what the PR states and leave the default out.
- The ticket asks that HQ's app picker works for learn-less opportunities. The PR only adds a test; it states no behaviour beyond the picker working.
- The Confluence pages "Creating a New Opportunity", "Managing API keys for an Opportunity" and "Managing Credentials" are out of date for pilot users, left until the feature rolls out beyond the pilot.

### PR 1905

npm audit fix

- PR: https://github.com/dimagi/commcare-connect/pull/1905 (merged 2026-12-08)
- Ticket: none linked

Stories: none. A dependency update with no intended change in behaviour.

### PR 1858

chore(deps): bump step-security/harden-runner from 2.22.4 to 2.23.0

- PR: https://github.com/dimagi/commcare-connect/pull/1858 (merged 2026-12-08)
- Ticket: none linked

Stories: none. A GitHub Action version bump with no intended change in behaviour.

### PR 1861

chore(deps): bump getsentry/action-release from 3.8.0 to 3.9.1

- PR: https://github.com/dimagi/commcare-connect/pull/1861 (merged 2026-12-08)
- Ticket: none linked

Stories: none. A GitHub Action version bump with no intended change in behaviour.

### PR 1860

chore(deps): bump alibaba/open-code-review from 1.13.11 to 1.14.1

- PR: https://github.com/dimagi/commcare-connect/pull/1860 (merged 2026-12-08)
- Ticket: none linked

Stories: none. A GitHub Action version bump with no intended change in behaviour.

### PR 1859

chore(deps): bump astral-sh/setup-uv from 10.3.3 to 10.4.0

- PR: https://github.com/dimagi/commcare-connect/pull/1859 (merged 2026-12-08)
- Ticket: none linked

Stories: none. A GitHub Action version bump with no intended change in behaviour.

### PR 1862

chore(deps): bump anthropics/claude-code-action from 1.0.278 to 1.0.286

- PR: https://github.com/dimagi/commcare-connect/pull/1862 (merged 2026-12-08)
- Ticket: none linked

Stories: none. A GitHub Action version bump with no intended change in behaviour.

### PR 1866

chore(deps-dev): bump django-debug-toolbar from 6.3.0 to 8.0.0

- PR: https://github.com/dimagi/commcare-connect/pull/1866 (merged 2026-12-08)
- Ticket: none linked

Stories: none. A development-only dependency bump with no intended change in behaviour.

### PR 1892

chore(deps-dev): bump the npm-non-major group across 1 directory with 11 updates

- PR: https://github.com/dimagi/commcare-connect/pull/1892 (merged 2026-12-08)
- Ticket: none linked

Stories: none. A dependency bump with no intended change in behaviour.

### PR 1893

chore(deps): bump the python-non-major group across 1 directory with 7 updates

- PR: https://github.com/dimagi/commcare-connect/pull/1893 (merged 2026-12-08)
- Ticket: none linked

Stories: none. A dependency bump with no intended change in behaviour.

### PR 1842

chore(deps): update httpx[http2] requirement from >=0.24.1 to >=0.28.1

- PR: https://github.com/dimagi/commcare-connect/pull/1842 (merged 2026-12-08)
- Ticket: none linked

Stories: none. A dependency bump with no intended change in behaviour.

### PR 1903

chore: add inv celery to run a local Celery worker

- PR: https://github.com/dimagi/commcare-connect/pull/1903 (merged 2026-12-08)
- Ticket: none linked

Stories: none. Developer tooling only (a local `inv` command).

### PR 1901

fix(organization): speed up the context selector's visit stats query

- PR: https://github.com/dimagi/commcare-connect/pull/1901 (merged 2026-12-08)
- Ticket: none linked

Stories: none. A performance change: an index and a faster query for the context selector's visit counts. The PR says results are unchanged and states no user-visible target. Reverted by #1910, then restored by #1914.

Not recorded:

- Loading the visit stats asynchronously. The PR defers it until the effect of this change is known.

### PR 1894

feat: bulk suspend and unsuspend workers through the API (CI-1086)

- PR: https://github.com/dimagi/commcare-connect/pull/1894 (merged 2026-12-08)
- Ticket: https://dimagi.atlassian.net/browse/CI-1086
- Docs named: https://dimagi.atlassian.net/wiki/spaces/connectpublic/pages/3146940946/Connect+Worker+Suspension, ADR-0015, ADR-0016

Stories: [BS-0154 to BS-0162](#stories-from-pr-1894)

Not recorded:

- That concurrent suspend calls can't overwrite each other. The PR describes how the update is written, not what a caller sees.

### PR 1884

feat: log security events for access auditing (CCCT-3139)

- PR: https://github.com/dimagi/commcare-connect/pull/1884 (merged 2026-12-07)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-3139 (items 1 to 4)
- Docs: `docs/security-logging.md` (added by the PR); modelled on https://github.com/dimagi/connect-id/pull/388

Stories: [BS-0163 to BS-0183](#stories-from-pr-1884)

Not recorded:

- Ticket items 5 and 6 (Traefik access logs with real client IPs, CloudWatch log groups, retention and alarms on bursts of failed logins). Left out of this PR.
- JSON log lines and the user agent, which the ticket asked for. The PR chose `key=value` lines to match ConnectID and does not log the user agent.
- The contact export status page logging `permission_denied status=404` while answering 200 with a notice. The PR documents it as a known gap, not as intended behaviour.

### PR 1896

fix(opportunity): require a reason when rejecting visits (CI-1070)

- PR: https://github.com/dimagi/commcare-connect/pull/1896 (merged 2026-12-07)
- Ticket: https://dimagi.atlassian.net/browse/CI-1070

Stories: [BS-0184 to BS-0185](#stories-from-pr-1896)

Not recorded:

- What the reviewer sees when a whitespace-only reason passes the browser check and the server refuses it. A review (CodeRabbit) found that the modal closes with no message; the PR didn't change this.
- Requiring a reason when rejecting through the visit import file. The PR leaves it out; #1902 adds it later.

### PR 1849

chore: sync pre-commit hook versions with lockfiles and fix djlint findings

- PR: https://github.com/dimagi/commcare-connect/pull/1849 (merged 2026-12-07)
- Ticket: none linked

Stories: none. The only stated change is where the page-size selector sits in table footers, a layout detail rather than a behaviour.

Not recorded:

- The reformatting, added button types and other lint fixes. The PR says they change no behaviour.
- The Paid Amount card on the worker visits page. The PR describes it as balancing divs (a markup fix) with no stated change in what the user sees.

### PR 1890

Stop sending the monthly delivery reminder email

- PR: https://github.com/dimagi/commcare-connect/pull/1890 (merged 2026-12-07)
- Ticket: none linked
- Discussion named: https://dimagi.slack.com/archives/C0CF7FBT1B4/p1796122170581999 (not read)

Stories: [BS-0186](#stories-from-pr-1890)

### PR 1869

Add My reviews page for solicitation reviewers

- PR: https://github.com/dimagi/commcare-connect/pull/1869 (merged 2026-12-07)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-2624
- Spec the ticket links: https://github.com/dimagi/commcare-connect/pull/1263 (closed, not merged)

Stories: [BS-0187 to BS-0193](#stories-from-pr-1869)

Not recorded:

- The ticket's reviewer gate (reviewer can score, observer is read-only, an unassigned user is denied) and opening the scoring screen from the list. This PR only adds the list page; the scoring screen isn't part of it.
- The columns of the list (title, type, role, status, deadline) and its order by deadline. These are only in the code.

### PR 1810

Revert "Revert "Update app installation URL to get the latest release version""

- PR: https://github.com/dimagi/commcare-connect/pull/1810 (merged 2026-12-04)
- Ticket: https://dimagi.atlassian.net/browse/CI-815
- Related: https://github.com/dimagi/commcare-connect/pull/1799 (the original change, merged 2026-11-19) and https://github.com/dimagi/commcare-connect/pull/1809 (its revert, merged 2026-11-20, so it could go through QA). This PR puts #1799's change back.

Stories: [BS-0194 to BS-0195](#stories-from-pr-1810)

### PR 1745

fix: explain why opportunity setup can't load HQ domains or apps

- PR: https://github.com/dimagi/commcare-connect/pull/1745 (merged 2026-12-04)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-3079

Stories: [BS-0196 to BS-0212](#stories-from-pr-1745)

Not recorded:

- Domains whose app list takes HQ longer than 25 seconds will fail with "Couldn't load apps" until the list is fetched outside the web request. The PR names this as a known limit, left for later.
- The Confluence page "Managing API keys for an Opportunity" needs an update for the new select messages and the add-key error.

### PR 1887

feat(data_export): add an invoice detail endpoint and invoice fields to the v2 invoice list

- PR: https://github.com/dimagi/commcare-connect/pull/1887 (merged 2026-12-04)
- Ticket: https://dimagi.atlassian.net/browse/CI-1077

Stories: [BS-0213 to BS-0222](#stories-from-pr-1887)

Not recorded:

- That a custom invoice's detail returns no line items. Only the PR's test list says so.

### PR 1875

Add bulk shortlist, unshortlist and reject for applications

- PR: https://github.com/dimagi/commcare-connect/pull/1875 (merged 2026-12-03)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-2628
- Spec the ticket links: https://github.com/dimagi/commcare-connect/pull/1263 (closed, not merged)
- Doc named in the PR: https://dimagi.atlassian.net/wiki/spaces/connect/pages/3927179271/Solicitations (not yet updated)

Stories: [BS-0223 to BS-0232](#stories-from-pr-1875)

Not recorded:

- The ticket says reviewers can still score shortlisted applications and that rejecting closes their reviews. Scoring isn't in this PR, so neither is confirmed here.
- The ticket leaves open whether several changes to one application should send one email (to confirm with product).
- Showing the shortlisted column as a star instead of yes/no was suggested in review and left to product. PR 1898 later made that change.
- Nothing sets the `under_review` status until CCCT-2625 lands, so the actions do nothing on real data until then.

### PR 1886

ci: change when the QA agent is dispatched

- PR: https://github.com/dimagi/commcare-connect/pull/1886 (merged 2026-12-03)
- Ticket: none linked

Stories: none. The PR only changes when CI notifies the QA repository.

### PR 1881

ci: dispatch the QA agent on PR events and after prod deploys

- PR: https://github.com/dimagi/commcare-connect/pull/1881 (merged 2026-12-03)
- Ticket: none linked

Stories: none. The PR only adds CI workflows that notify the QA repository.

### PR 1885

fix(opportunity): renumber billed_entities migration after 0160_widen_invoice_amount_digits

- PR: https://github.com/dimagi/commcare-connect/pull/1885 (merged 2026-12-03)
- Ticket: none linked

Stories: none. The PR only renames a migration and changes what it depends on, so `migrate` runs again after PRs 1721 and 1874 each added a migration with the same number. No behaviour changed.

### PR 1721

Bill invoices to a configurable entity (part 1 of 2)

- PR: https://github.com/dimagi/commcare-connect/pull/1721 (merged 2026-12-03)
- Ticket: https://dimagi.atlassian.net/browse/CI-1049 (implements https://dimagi.atlassian.net/browse/CCC-445)
- Bug fixed in this PR: https://dimagi.atlassian.net/browse/CI-1059 (long text on the invoice PDF)
- Doc it names: https://dimagi.atlassian.net/wiki/spaces/connectpublic/pages/3146940891/Record+and+Track+Your+Invoice+in+Connect
- Part 2: https://github.com/dimagi/commcare-connect/pull/1737

Stories: [BS-0233 to BS-0244](#stories-from-pr-1721)

Not recorded:

- The Connect admin page for listing, adding, editing and deactivating billed entities and choosing the default, and the rule that only Connect admins can reach it. The ticket asks for them; PR 1737 (part 2) builds them.
- That editing or deactivating an entity doesn't change invoices already issued. The ticket asks the invoice to keep a copy of the name and address; the implementation reads them from the entity instead, and the lock that stops a used entity's name and address changing is in PR 1737.
- That an entity used by an invoice can't be deleted. This PR only gives it as a database setting and a test.
- A default Bill To per opportunity or per program. The ticket lists it as out of scope, a possible follow-up.

### PR 1880

docs(adr): require API parity with the UI (ADR-0016)

- PR: https://github.com/dimagi/commcare-connect/pull/1880 (merged 2026-12-03)
- Ticket: none linked

Stories: none. The PR only adds an ADR, a rule for developers. It changes no behaviour itself.

### PR 1874

fix(opportunity): widen invoice and payment amount precision to prevent overflow

- PR: https://github.com/dimagi/commcare-connect/pull/1874 (merged 2026-12-03)
- Ticket: none linked
- Sentry issue it fixes: https://dimagi.sentry.io/issues/7877560479/ (COMMCARE-CONNECT-14P)

Stories: [BS-0245 to BS-0246](#stories-from-pr-1874)

Not recorded:

- Amounts in USD, invoice line items and completed work still hold at most 99,999,999.99. The PR leaves them as they were because a reviewer said they don't need changing, not as a limit anyone asked for.

### PR 1736

docs(adr): record core domain and integration decisions (ADR-0003 to ADR-0013)

- PR: https://github.com/dimagi/commcare-connect/pull/1736 (merged 2026-12-02)
- Ticket: none linked

Stories: none. The PR only adds and renumbers ADRs and adds rules to `opportunity/PAYMENTS.md`; it says nothing in the code changes.

Not recorded:

- The PR lists places where the code differs from the new ADRs (a rejected visit still rejects its whole `CompletedWork` when `auto_approve_payments` is on; forms matched to an app on another server get a 400; an app used for learning by one opportunity and delivery by another isn't rejected). These are known gaps left for later, not behaviour this PR ships.

### PR 1715

Restrict editing payment unit and opportunity dates (CCCT-3014)

- PR: https://github.com/dimagi/commcare-connect/pull/1715 (merged 2026-12-02)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-3014 (epic CCCT-2883)
- Spec the ticket and PR name: https://github.com/dimagi/commcare-connect/blob/cb8e7c582b3dcb370e76d24f4af3917ef8166471/docs/specs/payment-rate-change.md (section 6.5, from #1586)
- Design doc the ticket names (not read): https://docs.google.com/document/d/16RgaTroDZc36ZnoAnqMhkt7uL41aj-VUq_pz50GVxeU
- QA test plan named in the ticket (not read): a Google Sheet
- Docs named in the PR (not updated yet): https://dimagi.atlassian.net/wiki/spaces/connectpublic/pages/3418619960/Payment+Units, https://dimagi.atlassian.net/wiki/spaces/connectpublic/pages/3418357872/Setting+up+a+Budget

Stories: [BS-0247 to BS-0271](#stories-from-pr-1715)

Not recorded:

- The spec's section 6.5 differs from what shipped: it allows today only when the unit has no visits, locks a unit once it has started and has any visits, keeps the start date before any scheduled pay rate change, and moves the Initial Rate with the start date. The PR follows the ticket's "updated spec" instead: today is allowed with trial visits, only non-trial visits lock the unit, and the date rules don't touch pay rates. The stories record what the PR and ticket state.
- The exact help text of the opportunity's start and end dates. The PR gives "Must cover its payment units: on or before <date>." and "on or after <date>."; a later commit ("update wording based on prod feedback") changed it to "Today to <date> (first payment unit start)." and "<date> or later (last payment unit end).". BS-0265 states the meaning without the wording.
- QA's note that inviting workers to an ended opportunity "requires extending its end date first" reads as a separate step, while the commit says an invite and an end date extension can go through in the same submission. BS-0270 records the commit's stated intent.
- That a locked start date holds when the field is re-enabled in the browser's devtools, or after the unit's deliver unit is swapped. Only QA's report says so.
- Translating the Budget page's date and budget errors. A commit with no stated change in behaviour beyond translation.
- A reviewer (Charl1996) asked whether the opportunity's start date should lock only once it has payable visits, as a unit's does. The author confirmed with product that it stays locked once the start day has passed (BS-0259), and offered to relax it later if product asks.

### PR 1867

Add an Invitations tab and filter panel to the marketplace

- PR: https://github.com/dimagi/commcare-connect/pull/1867 (merged 2026-12-02)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-2618
- Spec the ticket links: https://github.com/dimagi/commcare-connect/pull/1263 (closed, not merged)
- Doc named in the PR (not updated yet): https://dimagi.atlassian.net/wiki/spaces/connect/pages/3927179271/Solicitations

Stories: [BS-0272 to BS-0278](#stories-from-pr-1867)

Not recorded:

- The counts next to each tab and the number of filters applied on the filter button. Only the code and tests show them.
- The empty-state messages on the Invitations tab. Only the template shows them.

### PR 1868

Add weighted overall score for solicitation reviews

- PR: https://github.com/dimagi/commcare-connect/pull/1868 (merged 2026-12-01)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-2611
- Spec the ticket links: https://github.com/dimagi/commcare-connect/pull/1263 (Decision 3 of 3.3; closed, not merged)

Stories: none. The PR adds a scoring function with no callers yet and says there is no user-facing change.

Not recorded:

- The overall score itself: the sum of each criterion's score / 10 × its weight, out of 100, rounded half up to two decimals, as in the ticket's example (74 / 100). Nothing shows it to a user yet.
- The PR description says only scored criteria count, but after review (Charl1996) the final commit counts unscored criteria as 0, so a partly scored draft shows a lower score. Record this with the PR that first shows the score.

### PR 1831

Schedule solicitations to go live at a set time

- PR: https://github.com/dimagi/commcare-connect/pull/1831 (merged 2026-11-30)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-3029
- Doc named in the PR (covers the Connect Labs version, not updated): https://dimagi.atlassian.net/wiki/spaces/connect/pages/3927179271/Solicitations

Stories: [BS-0279 to BS-0297](#stories-from-pr-1831)

Not recorded:

- Whether go-live is a date or a date and time. The ticket leaves it to product and the PR says the question is still open; the PR ships a whole hour in UTC (BS-0281).
- Earlier versions of the PR worked out a solicitation's status from its dates at request time. After review (SmittieC) the stored status became the only source of truth, set by the hourly task. This also removed the rule already on `main` that an active solicitation counts as closed from its deadline before the task runs; BS-0295 records the new behaviour.
- A duplicate invitation email if a Program Manager publishes or reschedules in the same second the hourly task takes the solicitation live. The author calls it a narrow, accepted race, not intended behaviour.
- Retrying failed invitation emails. The author says it is out of scope.
- An ADR for the status decision. A reviewer asked for one; the author offered a follow-up PR.
- Which organization's scheduled solicitations a user can move back to draft. Only the test list says "only own, scheduled solicitations".

### PR 1777

feat: add header context selector

- PR: https://github.com/dimagi/commcare-connect/pull/1777 (merged 2026-11-30)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-2908
- Bug found in QA and fixed in this PR: https://dimagi.atlassian.net/browse/CCCT-3121 (Apply on a program opened the Opportunities list instead of the Programs list)
- Not reachable: the QA test plan (Google Sheets) linked from the ticket

Stories: [BS-0298 to BS-0316](#stories-from-pr-1777)

Not recorded:

- The ticket asked for the selector to show only active programs and opportunities by default, with a filter to show past ones. The PR lists every opportunity, test and inactive included, and has no Active/All filter. A review bot raised this; the PR description is the later statement of intent.
- The ticket asked for the header button to show the full context as breadcrumbs. The PR's header shows only the organization's name. An earlier Jira comment by the author described breadcrumbs and an Active/All filter, which the final PR does not have.
- The ticket said the ID number can be removed; the PR doesn't say whether it was.
- The ticket's comment split visit totals and last visit dates into a separate ticket, but the PR includes them, so they are recorded.
- The PR description says visit totals are counted on each open and not cached. The commits and code cache them per opportunity, cleared when a new visit arrives, after a reviewer suggested caching. The description and the code disagree, so neither is recorded.
- That the panel loads its data only the first time it is opened on a page. An implementation detail.

### PR 1824

Show payment unit pay columns to network managers as well

- PR: https://github.com/dimagi/commcare-connect/pull/1824 (merged 2026-11-30)
- Ticket: https://dimagi.atlassian.net/browse/CI-1058

Stories: [BS-0317 to BS-0318](#stories-from-pr-1824)

Not recorded:

- A review bot flagged that anyone with view access to the opportunity now sees the org pay column. The author replied that showing it to all users who can open the table is intended; BS-0317 covers network managers, as the ticket asks.

### PR 1748

fix: refuse HQ API keys that can't create mobile workers

- PR: https://github.com/dimagi/commcare-connect/pull/1748 (merged 2026-11-30)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-3081
- QA bug it fixes: https://dimagi.atlassian.net/browse/CCCT-3078

Stories: [BS-0319 to BS-0324](#stories-from-pr-1748)

Not recorded:

- The text of the refusal message (it names the domain and the "Edit Mobile Workers" and "Access APIs" permissions). Only the code and a review thread give it.
- When HQ refuses one domain and can't be reached for the other, only the refusal is shown. The author says in review that this is deliberate and matches the web form, but the PR description doesn't state it.
- The "start learning" 500 error that a refused key caused is fixed separately in PR 1746.
- The Confluence pages "Managing API keys for an Opportunity", "Project Delivery Guide" and "Run Your First Connect Opportunity" are listed as needing the new permission requirement.

### PR 1803

Support learn module time estimates in minutes

- PR: https://github.com/dimagi/commcare-connect/pull/1803 (merged 2026-11-30)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-2972
- Not reachable: the suggested implementation (Google Doc) linked from the ticket

Stories: [BS-0325 to BS-0332](#stories-from-pr-1803)

Not recorded:

- A learn form whose module has neither an hours nor a minutes estimate is refused with a 400 ("Learn module `<slug>` has no time estimate"). Only a commit and a review reply state it, not the PR description or ticket.
- A mismatch between the hours and minutes estimates is logged. An internal detail.
- Whether module durations show in minutes on the phone depends on HQ/Vellum and mobile changes outside this PR. Dropping the hours field is a planned follow-up.

### PR 1854

fix(opportunity): retry add_connect_users on transient ConnectID outages

- PR: https://github.com/dimagi/commcare-connect/pull/1854 (merged 2026-11-27)
- Ticket: none linked
- Sentry issue it fixes: https://dimagi.sentry.io/issues/7869386856/ (COMMCARE-CONNECT-14K), not reachable

Stories: [BS-0333 to BS-0336](#stories-from-pr-1854)

Not recorded:

- When the task runs inline (`CELERY_TASK_ALWAYS_EAGER`, local development and tests), it raises the original error instead of retrying. Local development behaviour only.

### PR 1779

Add reviewer and observer management to solicitations

- PR: https://github.com/dimagi/commcare-connect/pull/1779 (merged 2026-11-27)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-2614
- Spec the ticket links: https://github.com/dimagi/commcare-connect/pull/1263 (closed, not merged)

Stories: [BS-0337 to BS-0348](#stories-from-pr-1779)

Not recorded:

- What each role allows. The ticket says a reviewer can score applications and an observer can read the scores, but scoring isn't part of this PR.
- The PR description calls the column "Reviewers" and the menu item "Manage reviewers". A later commit renamed the UI to "Review Team"; the stories use the shipped names.
- The role picker starts on "Reviewer". A review bot suggested forcing an explicit choice; the author kept the default on purpose, so it is a design choice rather than a stated requirement.
- A reviewer (snopoke) asked for a button in the assignment email that opens the solicitation. The author left it for CCCT-2624, as reviewers had no page they could reach yet.

### PR 1852

feat(solicitation): list the applications an organization's solicitations received

- PR: https://github.com/dimagi/commcare-connect/pull/1852 (merged 2026-11-27)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-2626
- Spec the ticket links: https://github.com/dimagi/commcare-connect/pull/1263 (closed, not merged)

Stories: [BS-0349 to BS-0362](#stories-from-pr-1852)

Not recorded:

- The default order of the list. The code orders by newest first, but no source says so.
- How review progress is shown (the ticket suggests a bar) and how the counts are worded. Only the code shows this.
- A review bot suggested cancelling a filter request when a newer one starts, so a late response can't undo a newer filter choice. The PR didn't take it up.
- Reviewers asked for the solicitation parameter in the Responses link to be URL-encoded; the author left it for a follow-up (done in PR 1906).

### PR 1807

docs: ADRs for one access model and a shared service layer

- PR: https://github.com/dimagi/commcare-connect/pull/1807 (merged 2026-11-27)
- Ticket: none linked

Stories: none. The PR only adds two proposed ADRs (ADR-0002 and ADR-0003). No behaviour changed.

### PR 1847

feat(solicitation): solicitation details on the marketplace

- PR: https://github.com/dimagi/commcare-connect/pull/1847 (merged 2026-11-26)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-2619
- Spec the ticket links: https://github.com/dimagi/commcare-connect/pull/1263 (closed, not merged)

Stories: [BS-0363 to BS-0372](#stories-from-pr-1847)

Not recorded:

- The ticket's Apply button that routes through login to the apply flow. The PR leaves it for CCCT-2620; only a disabled placeholder button ships.
- A commit showed a "this solicitation is closed" message instead of a 404 for closed solicitations. A later commit in the same PR reverted it, so closed solicitations return 404 again.
- The card redesign's closing-soon badge. The commit names the badge but not when it appears; the number of days is only in the code.
- The layout of the redesigned cards and details page (banner, badges, fact tiles, scope excerpt). These are design details, not stated as requirements.
- Sentry noted that a logged-out invitee who follows the invitation email's link to a private solicitation gets a 404 rather than a login page. The PR didn't change this.
- A review bot noted that "Closes today" is shown for any deadline less than 24 hours away, even when it falls tomorrow. The PR didn't change this.

### PR 1826

feat(opportunity): streamline FLW notifications

- PR: https://github.com/dimagi/commcare-connect/pull/1826 (merged 2026-11-26)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-2892
- Doc the ticket links: a Google Doc on streamlining worker notifications (not reachable)
- Related: dimagi/connect-id#373 (ConnectID change that stops the push)
- Docs named as out of date: https://dimagi.atlassian.net/wiki/spaces/connectpublic/pages/3146908031/Push+Notifications, https://dimagi.atlassian.net/wiki/spaces/connectpublic/pages/3203072134/Opportunity+Invitation

Stories: [BS-0373 to BS-0375](#stories-from-pr-1826)

Not recorded:

- The "Task Completed" notification stops being pushed only once dimagi/connect-id#373 is deployed. Until then ConnectID ignores the new setting and still pushes it.
- The ticket asks for all changes in its linked Google Doc. That doc couldn't be read, so any other changes it lists are not checked here.

### PR 1768

Add close and cancel actions to solicitations

- PR: https://github.com/dimagi/commcare-connect/pull/1768 (merged 2026-11-26)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-2616 (including the QA summary of what changed in its comments)
- Spec the ticket links: https://github.com/dimagi/commcare-connect/pull/1263 (`docs/superpowers/specs/2026-06-09-solicitations-design.md`, closed, not merged)

Stories: [BS-0376 to BS-0385](#stories-from-pr-1768)

Not recorded:

- The ticket says closed and cancelled solicitations block new applications. The apply flow did not exist yet when this merged, and QA left those cases blocked, so it is not recorded here.
- The success messages ("Solicitation closed.", "Solicitation cancelled.") appear only in the code.
- QA found the row menu can't be reached by keyboard (CCCT-3122), and a stale popup submit gives no feedback (CCCT-3102, accepted as a known limitation). Neither is intended behaviour.
- PRs 1779 and 1831, merged after this one, change parts of this flow (reviewers on closed solicitations, scheduled solicitations); they are not yet in this file.
- The combined QA test plan is a Google Sheet, which could not be read.

### PR 1850

docs: link Jira tickets in PRs with 'closes'

- PR: https://github.com/dimagi/commcare-connect/pull/1850 (merged 2026-11-25)
- Ticket: none linked

Stories: none. The PR only changes contributor guidance in `pr_guidelines.md`.

### PR 1837

chore(deps): bump j178/prek-action from 3.1.0 to 3.1.1

- PR: https://github.com/dimagi/commcare-connect/pull/1837 (merged 2026-11-25)
- Ticket: none linked

Stories: none. A GitHub Action version bump with no intended change in behaviour.

### PR 1838

chore(deps-dev): bump postcss from 8.5.32 to 8.5.33 in the npm-non-major group

- PR: https://github.com/dimagi/commcare-connect/pull/1838 (merged 2026-11-25)
- Ticket: none linked

Stories: none. A development-only dependency bump with no intended change in behaviour.

### PR 1840

chore(deps): bump the python-non-major group with 3 updates

- PR: https://github.com/dimagi/commcare-connect/pull/1840 (merged 2026-11-25)
- Ticket: none linked

Stories: none. A dependency bump (flatten-dict, djlint, prek) with no intended change in behaviour.

### PR 1841

chore(deps): bump python-slugify from 8.0.4 to 9.2.0

- PR: https://github.com/dimagi/commcare-connect/pull/1841 (merged 2026-11-25)
- Ticket: none linked

Stories: none. A dependency bump with no intended change in behaviour.

### PR 1844

chore(deps-dev): update gunicorn[gevent] requirement from >=21.2.0 to >=27.0.1

- PR: https://github.com/dimagi/commcare-connect/pull/1844 (merged 2026-11-25)
- Ticket: none linked

Stories: none. A dependency bump with no intended change in behaviour.

### PR 1801

feat(solicitation): public marketplace list and filters

- PR: https://github.com/dimagi/commcare-connect/pull/1801 (merged 2026-11-25)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-2617
- Spec the ticket links: https://github.com/dimagi/commcare-connect/pull/1263 (`docs/superpowers/specs/2026-06-09-solicitations-design.md`, closed, not merged)
- Doc named in the PR: https://dimagi.atlassian.net/wiki/spaces/connect/pages/3927179271/Solicitations

Stories: [BS-0386 to BS-0402](#stories-from-pr-1801)

Not recorded:

- Cards don't link anywhere yet. The detail page is CCCT-2619, and the look of the cards and filter bar is left for a follow-up ticket.
- A reviewer asked for a budget filter and for the marketing pages' header; both were left for follow-up tickets.
- A reviewer suggested moving "Marketplace" under the Solicitations sidebar item. The author kept it separate because that section is only for program manager admins.
- The ticket asks for a button on the public marketing page; a separate ticket (CCCT-3085) covers it.

### PR 1687

feat: allow rotating an opportunity's HQ API key after workers join

- PR: https://github.com/dimagi/commcare-connect/pull/1687 (merged 2026-11-25)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-2249
- PRs merged into this one before it reached `main`: https://github.com/dimagi/commcare-connect/pull/1712 (block removing a member whose key is in use), https://github.com/dimagi/commcare-connect/pull/1735 (check the key on the setup page)
- Doc named in PR 1712: https://dimagi.atlassian.net/wiki/spaces/connectpublic/pages/4522541061/Managing+API+keys+for+an+Opportunity

Stories: [BS-0403 to BS-0426](#stories-from-pr-1687)

Not recorded:

- PR 1712 said the organization running an opportunity counts as managing its key. A later commit in this PR, and the author's answer on the ticket, narrowed this to the program's owner and funder organizations only. The stories record the final rule.
- The Confluence page gives the warning as "who no longer has access to the <program> program"; the code says "who can no longer manage the <program> program". A commit explains the code's wording is the intended one.
- The PR notes that a key is only checked for read access to the apps, so a key without "Edit Mobile Workers" saves and then fails new claims. That is a known gap (CCCT-3081, PR 1748), not intended behaviour.
- Audited key changes and the "own keys only" check on the setup forms are from PR 1701, not this PR.
- That a program organization's members get a 404 on the Edit page was confirmed on the ticket, but comes from PR 1700.
- The add-key popup has no focus trap; the author left that for an app-wide change.
- A reviewer (snopoke) asked about OAuth instead of API keys and about a page for managing keys. Nothing was decided.
- The QA test plan is a Google Sheet, which could not be read.

### PR 1836

chore(deps): bump alibaba/open-code-review from 1.13.10 to 1.13.11

- PR: https://github.com/dimagi/commcare-connect/pull/1836 (merged 2026-11-25)
- Ticket: none linked

Stories: none. A GitHub Action version bump with no intended change in behaviour.

### PR 1843

chore(deps): bump django from 5.2.17 to 5.2.19

- PR: https://github.com/dimagi/commcare-connect/pull/1843 (merged 2026-11-25)
- Ticket: none linked

Stories: none. A Django security patch release with no intended change in Connect's behaviour.

### PR 1835

chore(deps): bump anthropics/claude-code-action from 1.0.276 to 1.0.278

- PR: https://github.com/dimagi/commcare-connect/pull/1835 (merged 2026-11-25)
- Ticket: none linked

Stories: none. A GitHub Action version bump with no intended change in behaviour.

### PR 1845

fix(users): reject sms status callbacks missing MessageSid

- PR: https://github.com/dimagi/commcare-connect/pull/1845 (merged 2026-11-25)
- Ticket: none linked
- Sentry issue it fixes: https://dimagi.sentry.io/issues/7734074585/ (COMMCARE-CONNECT-12Y, not reachable)

Stories: [BS-0427](#stories-from-pr-1845)

### PR 1834

chore(deps-dev): upgrade Babel to 8 (core + presets together)

- PR: https://github.com/dimagi/commcare-connect/pull/1834 (merged 2026-11-24)
- Ticket: none linked

Stories: none. A development-only build tooling upgrade. The PR says there is no product change.

### PR 1793

chore(deps): update tablib[xlsx] requirement from >=3.5.0 to >=3.10.0

- PR: https://github.com/dimagi/commcare-connect/pull/1793 (merged 2026-11-24)
- Ticket: none linked

Stories: none. A dependency bump with no intended change in behaviour.

### PR 1795

chore(deps): bump django-filter from 25.1 to 26.2

- PR: https://github.com/dimagi/commcare-connect/pull/1795 (merged 2026-11-24)
- Ticket: none linked

Stories: none. A dependency bump with no intended change in behaviour.

### PR 1794

chore(deps-dev): update django-storages[boto3] requirement from >=1.13.2 to >=1.14.6

- PR: https://github.com/dimagi/commcare-connect/pull/1794 (merged 2026-11-24)
- Ticket: none linked

Stories: none. A dependency bump with no intended change in behaviour.

### PR 1789

chore(deps): bump j178/prek-action from 2.0.6 to 3.1.0

- PR: https://github.com/dimagi/commcare-connect/pull/1789 (merged 2026-11-24)
- Ticket: none linked

Stories: none. A GitHub Action version bump with no intended change in behaviour.

### PR 1788

chore(deps): bump astral-sh/setup-uv from 4.2.0 to 10.3.3

- PR: https://github.com/dimagi/commcare-connect/pull/1788 (merged 2026-11-24)
- Ticket: none linked

Stories: none. A GitHub Action version bump with no intended change in behaviour.

### PR 1791

chore(deps): bump softprops/action-gh-release from 2.6.2 to 3.0.4

- PR: https://github.com/dimagi/commcare-connect/pull/1791 (merged 2026-11-24)
- Ticket: none linked

Stories: none. A GitHub Action version bump with no intended change in behaviour.

### PR 1804

Measure form receiver volume and processing time

- PR: https://github.com/dimagi/commcare-connect/pull/1804 (merged 2026-11-24)
- Ticket: none linked
- Doc it changes: `commcare_connect/form_receiver/README.md` ("Metrics" section)

Stories: [BS-0428 to BS-0435](#stories-from-pr-1804)

Not recorded:

- The Celery tasks that run after the commit (attachments, notifications) are left out of the processing time. This is a limit of what is measured, not a behaviour.
- A review bot asked how a form holding both a deliver and a learn block is counted when the learn part is a duplicate. The author said such a form is recorded as `duplicate` with `app_type` `none`, and that it doesn't happen in practice. No source states this as intended.

### PR 1734

chore: upgrade vulnerable npm and Python dependencies

- PR: https://github.com/dimagi/commcare-connect/pull/1734 (merged 2026-11-24)
- Ticket: none linked

Stories: none. A dependency update with no intended change in behaviour; the PR says there are no user-facing changes.

Not recorded:

- A review bot warned that the jwcrypto upgrade rejects HS256 client secrets shorter than 32 bytes, so such OAuth clients could stop receiving ID tokens. No source says whether this is intended.

### PR 1833

Add ADR-0002: TypeScript for front-end modules

- PR: https://github.com/dimagi/commcare-connect/pull/1833 (merged 2026-11-24)
- Ticket: none linked

Stories: none. The PR only adds an ADR, a rule for developers. It changes no behaviour itself.

### PR 1649

Address LLO Directory Feedback

- PR: https://github.com/dimagi/commcare-connect/pull/1649 (merged 2026-11-24)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-3023
- Bug ticket named in a review reply: https://dimagi.atlassian.net/browse/CCCT-3069 (an invalid `test` URL value showed test organizations)
- Doc named in the PR: https://dimagi.atlassian.net/wiki/spaces/connect/pages/4512546818/LLO+Directory

Stories: [BS-0436 to BS-0451](#stories-from-pr-1649)

Not recorded:

- Styling changes: the search box, filters and Apply button are the same height, the search box is as wide as the filters, the search placeholder is "Search", Reset is an icon button with a tooltip, and searchable dropdowns across the app have rounded corners. These are layout details rather than behaviours.
- The ticket asked for the point of contact warning to end with "Do you want to proceed?". The PR shows a warning under the field without asking for confirmation.
- A commit lists the Deliver tab's payment units in creation order. The PR describes it only as a fix for a test failing on `main`, not as an intended change, and the ticket doesn't mention it.
- A review bot noted that the point of contact warning can be stale if another user changes the organization's point of contact while the form is open. The author chose not to handle this edge case.

### PR 1832

Address remaining review comments on the tag input

- PR: https://github.com/dimagi/commcare-connect/pull/1832 (merged 2026-11-24)
- Ticket: none linked
- Follow-up to: https://github.com/dimagi/commcare-connect/pull/1747

Stories: [BS-0452 to BS-0455](#stories-from-pr-1832)

Not recorded:

- The PR description says the URL error now names `http://` or `https://`. Its last commit ("list every accepted URL scheme") makes it list `ftp://` and `ftps://` too, which is what shipped. BS-0452 follows the commit.

### PR 1830

Docker: graceful shutdown, matched Python versions, faster builds, slimmer image

- PR: https://github.com/dimagi/commcare-connect/pull/1830 (merged 2026-11-24)
- Ticket: none linked

Stories: [BS-0456 to BS-0457](#stories-from-pr-1830)

Not recorded:

- Requests that run longer than 30 seconds are still cut off when a container stops, because gunicorn's graceful timeout and Kamal's stop wait time are both 30 seconds. A reviewer raised this; the change was left to a later decision.
- Matched Python versions, build caching, a smaller image and read-only application files. These change how the image is built, not what the app does.
- The compiled Tailwind CSS loses 15 unused selectors. The PR says no page uses them.

### PR 1747

Enter phone numbers, emails and EOI links as tags

- PR: https://github.com/dimagi/commcare-connect/pull/1747 (merged 2026-11-24)
- Ticket: none linked
- Docs named in the PR: https://dimagi.atlassian.net/wiki/spaces/connectpublic/pages/3146940568/Add+Connect+Workers+to+an+Opportunity, https://dimagi.atlassian.net/wiki/spaces/connect/pages/4512546818/LLO+Directory (both not updated yet)
- Related: https://github.com/dimagi/commcare-connect/pull/1832 (follow-up that addressed the remaining review comments, merged 2026-11-24)
- Not reachable: the Slack thread and the Loom demo the PR links.

Stories: [BS-0458 to BS-0469](#stories-from-pr-1747)

Not recorded:

- The separator keys for the email field (comma, space or Enter) and the EOI link field (space or Enter). They appear only in the code and the new help texts; the PR only says the Confluence page should name them.
- The phone number rules ("+" then 7 to 14 digits, with spaces, brackets, dots and hyphens stripped) and the email and URL checks. These are only in the code and a commit message.
- The Edit Opportunity page also loads the phone number tag input. Only the code shows this.
- Turning the tag input into a shared UI component in Claude artifacts. The PR leaves it for later.

### PR 1822

feat(opportunity): split shared deliver units and require an opportunity

- PR: https://github.com/dimagi/commcare-connect/pull/1822 (merged 2026-11-24)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-3057
- Design doc: https://claude.ai/artifact/KNtSQeJNNzGb1f4GrwxEzH ("Linking DeliverUnit directly to Opportunity", part 2 and "Outcome")
- Related: https://github.com/dimagi/commcare-connect/pull/1771 (part 1, merged 2026-11-19)

Stories: [BS-0470 to BS-0481](#stories-from-pr-1822)

Not recorded:

- A deliver unit left on another opportunity's payment unit is detached from it, and loses its optional flag. This is a step of the data migration whose visible result is BS-0470 and BS-0471.
- Deleting an opportunity now deletes its visits before its deliver units, so a visit with no worker access no longer blocks the deletion. This only stops the deletion failing.
- Completed work of older opportunities is not recalculated after the split. The design doc decides against it.

### PR 1778

feat(invoice): show LLO main contact on invoice PDF

- PR: https://github.com/dimagi/commcare-connect/pull/1778 (merged 2026-11-23)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-2741
- Not reachable: the finance requirements Google Doc the ticket links (https://docs.google.com/document/d/1SvbBWu2pnIpY8zSFyjApLtcV92ygbM71rEvM2xvT_GU).

Stories: [BS-0482 to BS-0487](#stories-from-pr-1778)

Not recorded:

- The ticket's other items (organization name, LLO address, the banking-details reminder and the authorization note with timestamp and user). The PR says they were already on the PDF.
- The simulation changes (`org_profile` and `contact` steps, and the `payments` scenario's address and main contact). Local-dev tooling.

### PR 1829

build: install postgresql-client in the app image for dbshell

- PR: https://github.com/dimagi/commcare-connect/pull/1829 (merged 2026-11-23)
- Ticket: none linked

Stories: none. The PR adds a package to the app container image so `./manage.py dbshell` works there. It changes nothing in the application.

### PR 1827

docs: fix stale facts in agent instructions

- PR: https://github.com/dimagi/commcare-connect/pull/1827 (merged 2026-11-23)
- Ticket: none linked

Stories: none. The PR only changes agent instruction files.

### PR 1825

refactor(dependabot-pr-review): split lockdiff report() and triage main()

- PR: https://github.com/dimagi/commcare-connect/pull/1825 (merged 2026-11-23)
- Ticket: none linked

Stories: none. A refactor of a developer skill's scripts with no change in behaviour.

### PR 1823

feat(claude): add pr-impact skill for grading PR risk

- PR: https://github.com/dimagi/commcare-connect/pull/1823 (merged 2026-11-23)
- Ticket: none linked

Stories: none. The PR adds a developer skill and `docs/core-flows.md`. The PR says there is no user-facing change.

### PR 1813

chore(deps): bump anthropics/claude-code-action from 1.0.275 to 1.0.276

- PR: https://github.com/dimagi/commcare-connect/pull/1813 (merged 2026-11-23)
- Ticket: none linked

Stories: none. A GitHub Action version bump with no intended change in behaviour.

### PR 1814

chore(deps): bump alibaba/open-code-review from 1.13.8 to 1.13.10

- PR: https://github.com/dimagi/commcare-connect/pull/1814 (merged 2026-11-23)
- Ticket: none linked

Stories: none. A GitHub Action version bump with no intended change in behaviour.

### PR 1809

Revert "Update app installation URL to get the latest release version"

- PR: https://github.com/dimagi/commcare-connect/pull/1809 (merged 2026-11-20)
- Ticket: none linked (the reverted change was for https://dimagi.atlassian.net/browse/CI-815)
- Related: https://github.com/dimagi/commcare-connect/pull/1799 (the change this reverts, merged 2026-11-19) and https://github.com/dimagi/commcare-connect/pull/1810 (which puts it back, merged 2026-12-04)

Stories: [BS-0488 to BS-0489](#stories-from-pr-1809)

Not recorded:

- The PR reverts #1799 only so it can go through QA first; #1810 later restores it.

### PR 1798

feat(simulation): solicitation steps and scenario

- PR: https://github.com/dimagi/commcare-connect/pull/1798 (merged 2026-11-20)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-2617

Stories: none. The PR only changes the `simulation` app, which is local-dev tooling and ships in neither staging nor production.

### PR 1786

Add a ui-demo skill that records verified UI demo videos

- PR: https://github.com/dimagi/commcare-connect/pull/1786 (merged 2026-11-20)
- Ticket: none linked

Stories: none. The PR adds a developer skill. The PR says there is no user-facing change.

### PR 1808

Fix conflicting 0155 opportunity migrations on main

- PR: https://github.com/dimagi/commcare-connect/pull/1808 (merged 2026-11-20)
- Ticket: none linked

Stories: none. The PR renumbers a migration so the migration history has one leaf again. No behaviour changed.

### PR 1771

fix(opportunity): give each opportunity its own deliver units

- PR: https://github.com/dimagi/commcare-connect/pull/1771 (merged 2026-11-19)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-3057
- Design doc: https://claude.ai/artifact/KNtSQeJNNzGb1f4GrwxEzH ("Linking DeliverUnit directly to Opportunity", part 1, "Form processing" and "Outcome")
- Docs named in the PR (not yet checked by the PR): https://dimagi.atlassian.net/wiki/spaces/connect/pages/3062497315/Project+Delivery+Guide, https://dimagi.atlassian.net/wiki/spaces/connectpublic/pages/3418619969/Deliver+Units, https://dimagi.atlassian.net/wiki/spaces/connectpublic/pages/3418619960/Payment+Units

Stories: [BS-0490 to BS-0500](#stories-from-pr-1771)

Not recorded:

- How the migration picks each existing unit's owner (the payment unit's opportunity if it still uses the app, then the running opportunity on the app, then the latest one) and how it treats duplicate slugs. These are data migration rules; BS-0495 and BS-0496 record the intended result.
- A reactivated opportunity whose unit the migration gave to a later opportunity gets a fresh unit, and its old visits stay on the other unit. Review left this for part 2 (PR 1822).
- Deleting an opportunity still deletes deliver units by their payment unit's opportunity. The PR keeps this as before; PR 1822 changes it (BS-0481).

### PR 1805

ci: label PRs included in a production deploy

- PR: https://github.com/dimagi/commcare-connect/pull/1805 (merged 2026-11-19)
- Ticket: none linked

Stories: none. The PR only changes the deploy workflow, to add a `deployed: production` label on GitHub to each PR a production deploy ships. That is CI tooling, not app behaviour.

### PR 1806

Restyle Toggles & Switches page and confirm changes with a message

- PR: https://github.com/dimagi/commcare-connect/pull/1806 (merged 2026-11-19)
- Ticket: none linked
- Doc it names: https://dimagi.atlassian.net/wiki/spaces/connect/pages/3727261698/Release+toggles+in+CommCare+Connect

Stories: [BS-0501 to BS-0504](#stories-from-pr-1806)

Not recorded:

- The headings and empty-state text using the shared style classes. A styling change, with no behaviour to test.
- A review bot noted that a switch flipped from a stale page (opened before someone else changed it) saves the opposite of the current state rather than the state shown. Nobody addressed or confirmed it.
- The PR says the restyled page hadn't been checked in a browser yet.

### PR 1770

fix(opportunity): drop the opportunity_opportunity.managed column

- PR: https://github.com/dimagi/commcare-connect/pull/1770 (merged 2026-11-19)
- Ticket: none linked (follow-up to https://github.com/dimagi/commcare-connect/pull/1766)

Stories: none. The PR only drops a database column nothing reads any more. No user-facing change.

Not recorded:

- The opportunity API still returns a constant `"managed": true`. The PR leaves it for a team decision, not as intended behaviour.

### PR 1799

Update app installation URL to get the latest release version

- PR: https://github.com/dimagi/commcare-connect/pull/1799 (merged 2026-11-19)
- Ticket: https://dimagi.atlassian.net/browse/CI-815
- Reverted by: https://github.com/dimagi/commcare-connect/pull/1809 (merged 2026-11-20), so the change could go through QA first

Stories: none. Reverted by PR 1809 the next day.

### PR 1760

fix(microplanning): count visits from all workers in work area status

- PR: https://github.com/dimagi/commcare-connect/pull/1760 (merged 2026-11-19)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-2956
- Spec the ticket links: https://github.com/dimagi/commcare-connect/pull/1590 (work area reassignment design)
- Doc it names: https://dimagi.atlassian.net/wiki/spaces/connectpublic/pages/3952410638/Microplanning+Setup

Stories: [BS-0505 to BS-0506](#stories-from-pr-1760)

Not recorded:

- The status change is still recorded in the history under the current worker's name. The PR says the spec accepts this; it is a known limit, not a behaviour asked for.
- The one-off recalculation of out-of-date work areas after deploy. A deployment step, not app behaviour.

### PR 1784

ci: add actionlint and zizmor

- PR: https://github.com/dimagi/commcare-connect/pull/1784 (merged 2026-11-19)
- Ticket: none linked

Stories: none. The PR only changes CI: it adds workflow linters and fixes what they found in the GitHub workflows.

### PR 1785

fix(simulation): schedule learn forms after the recorded learn start

- PR: https://github.com/dimagi/commcare-connect/pull/1785 (merged 2026-11-19)
- Ticket: none linked

Stories: none. The PR only changes the simulation app, which builds local development data, to fix a flaky test.

### PR 1782

feat(data_export): API for assigning tasks to workers

- PR: https://github.com/dimagi/commcare-connect/pull/1782 (merged 2026-11-19)
- Ticket: https://dimagi.atlassian.net/browse/CI-1060
- Docs it names: https://dimagi.atlassian.net/wiki/spaces/connectpublic/pages/3952312339/Tasking+Setup, https://dimagi.atlassian.net/wiki/spaces/connectpublic/pages/4124770327/Pulling+Data+from+Connect+A+Guide+for+Data+Engineers, https://dimagi.atlassian.net/wiki/spaces/connect/pages/3928293395/Task+Management

Stories: [BS-0507 to BS-0515](#stories-from-pr-1782)

Not recorded:

- Labs calling the endpoint. Labs must first add the `write` scope to its OAuth scopes; that is Labs work, not part of this PR.
- The status code for a successful call (201) and for refused callers (403, or 404 for a caller without access to the opportunity). Only the tests show these.

### PR 1783

ci: run the Claude review past minor OCR findings

- PR: https://github.com/dimagi/commcare-connect/pull/1783 (merged 2026-11-18)
- Ticket: none linked

Stories: none. The PR only changes the automated PR review workflow in CI.

### PR 1781

feat(users): RS256 signing and user claims for OIDC ID tokens

- PR: https://github.com/dimagi/commcare-connect/pull/1781 (merged 2026-11-18)
- Ticket: none linked

Stories: [BS-0516 to BS-0520](#stories-from-pr-1781)

Not recorded:

- The `sub` claim stays the user's database ID. The PR says it is unchanged, so this PR adds no behaviour there.
- The change to `inv django-settings` (printing the environment, showing a diff and asking before applying it). Developer tooling.

### PR 1780

test(opportunity): merge managed/non-managed CW status test suites

- PR: https://github.com/dimagi/commcare-connect/pull/1780 (merged 2026-11-18)
- Ticket: none linked (part of https://dimagi.atlassian.net/browse/CCCT-2417)

Stories: none. The PR only changes tests.

### PR 1773

refactor(program): drop "managed" from opportunity class and function names

- PR: https://github.com/dimagi/commcare-connect/pull/1773 (merged 2026-11-18)
- Ticket: none linked (part of https://dimagi.atlassian.net/browse/CCCT-2417)

Stories: none. A refactor with no change in behaviour.

Not recorded:

- The add-budget validation error now reads "Only program managers are allowed to add budgets." instead of ending "…for managed opportunities." A rewording of an existing message, not a new behaviour.
- The local-only `generate_sample_data` command's `--managed_opportunities` option is renamed `--pm_opportunities`. Developer tooling.

### PR 1769

refactor(program): fold opportunity init views into the program app

- PR: https://github.com/dimagi/commcare-connect/pull/1769 (merged 2026-11-18)
- Ticket: none linked (part of https://dimagi.atlassian.net/browse/CCCT-2417)

Stories: none. A refactor with no change in behaviour.

### PR 1776

fix(form_receiver): normalize XPath-style question paths and handle parser errors

- PR: https://github.com/dimagi/commcare-connect/pull/1776 (merged 2026-11-18)
- Ticket: none linked
- Sentry issue the PR fixes (not read): COMMCARE-CONNECT-XY

Stories: [BS-0521 to BS-0525](#stories-from-pr-1776)

Not recorded:

- The label the flag is shown with. This PR adds the flag without one; BS-0014 (PR 1945) records it.
- The error is also logged so that the Sentry alert keeps firing. Internal monitoring of a misconfigured rule.

### PR 1766

refactor: remove Opportunity.managed and null-program guards

- PR: https://github.com/dimagi/commcare-connect/pull/1766 (merged 2026-11-18)
- Ticket: none linked
- Part of https://dimagi.atlassian.net/browse/CCCT-2417 (named in the review comments)

Stories: [BS-0526](#stories-from-pr-1766)

Not recorded:

- The Supervising Organization field can now appear on the Edit page of an opportunity that used to be unmanaged. The PR calls this an edge case of the refactor, seen in practice only by superusers with all-organization access.
- Dropping the `managed` database column. The PR keeps it for one release and leaves the removal to a follow-up PR.

### PR 1743

chore(deps): bump anthropics/claude-code-action from 1.0.269 to 1.0.275

- PR: https://github.com/dimagi/commcare-connect/pull/1743 (merged 2026-11-17)
- Ticket: none linked

Stories: none. A GitHub Action version bump with no intended change in behaviour.

### PR 1744

chore(deps): bump alibaba/open-code-review from 1.13.3 to 1.13.8

- PR: https://github.com/dimagi/commcare-connect/pull/1744 (merged 2026-11-17)
- Ticket: none linked

Stories: none. A GitHub Action version bump with no intended change in behaviour.

### PR 1750

chore(deps): bump the npm-non-major group across 1 directory with 17 updates

- PR: https://github.com/dimagi/commcare-connect/pull/1750 (merged 2026-11-17)
- Ticket: none linked

Stories: none. A dependency bump (17 npm packages) with no intended change in behaviour.

### PR 1765

fix(oauth2): return invalid_scope instead of 500 when OIDC requested on app without signing algorithm

- PR: https://github.com/dimagi/commcare-connect/pull/1765 (merged 2026-11-17)
- Ticket: none linked
- Sentry issue the PR fixes (not read): COMMCARE-CONNECT-14A

Stories: [BS-0527 to BS-0529](#stories-from-pr-1765)

### PR 1764

chore: add inv find-new-clones and ignore jscpd's baseline cache

- PR: https://github.com/dimagi/commcare-connect/pull/1764 (merged 2026-11-17)
- Ticket: none linked

Stories: none. The PR only adds a developer command for finding duplicate code.

### PR 1763

fix(opportunity): hide unfinished deliveries from delivery_progress

- PR: https://github.com/dimagi/commcare-connect/pull/1763 (merged 2026-11-17)
- Tickets: https://dimagi.atlassian.net/browse/CI-1052, https://dimagi.atlassian.net/browse/CI-499

Stories: [BS-0530 to BS-0532](#stories-from-pr-1763)

Not recorded:

- The web worker tables' "Incomplete" column has the same problem, according to the author's review comment. This PR doesn't change it.
- The status rule from CI-499 (work moves to pending on its first visit). The PR leaves it unchanged.

### PR 1762

fix(opportunity): validate task due dates against the local date

- PR: https://github.com/dimagi/commcare-connect/pull/1762 (merged 2026-11-17)
- Ticket: none linked
- Docs named in the PR (still accurate, not changed): https://dimagi.atlassian.net/wiki/spaces/connectpublic/pages/3952312339/Tasking+Setup and https://dimagi.atlassian.net/wiki/spaces/connectpublic/pages/3417244053/Connect+Workers+Report

Stories: [BS-0533 to BS-0534](#stories-from-pr-1762)

Not recorded:

- Following a per-user timezone. The PR says the forms would follow one if it is ever activated, but nothing activates one today.

### PR 1761

chore(deps): bump the python-non-major group across 1 directory with 9 updates

- PR: https://github.com/dimagi/commcare-connect/pull/1761 (merged 2026-11-17)
- Ticket: none linked

Stories: none. A dependency bump (9 Python packages) with no intended change in behaviour.

### PR 1708

docs: add code organization rules for agents

- PR: https://github.com/dimagi/commcare-connect/pull/1708 (merged 2026-11-17)
- Ticket: none linked
- Proposal the rules come from: https://github.com/dimagi/commcare-connect/pull/1614

Stories: none. The PR adds code organization rules for agents and changes duplicate-code tooling. Its one code change queues the same background tasks in a different way.

### PR 1755

refactor(opportunity): move assigned-task views, forms and tables into submodules

- PR: https://github.com/dimagi/commcare-connect/pull/1755 (merged 2026-11-17)
- Ticket: none linked

Stories: none. A refactor with no change in behaviour.

Not recorded:

- The PR notes that task due dates were checked against the server's date. PR 1762 changes that.

### PR 1756

fix(opportunity): consistent breadcrumbs on Connect Workers pages

- PR: https://github.com/dimagi/commcare-connect/pull/1756 (merged 2026-11-17)
- Ticket: none linked
- Docs named in the PR: https://dimagi.atlassian.net/wiki/spaces/connectpublic/pages/3417244053/Connect+Workers+Report (doesn't mention breadcrumbs)

Stories: [BS-0535 to BS-0538](#stories-from-pr-1756)

Not recorded:

- The audio transcription page's breadcrumbs, which start at the program's name without "Programs". The PR calls this out of scope.

### PR 1746

fix(users): answer start learning with FAILED_USER_CREATE when HQ fails

- PR: https://github.com/dimagi/commcare-connect/pull/1746 (merged 2026-11-17)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-3078

Stories: [BS-0539](#stories-from-pr-1746)

Not recorded:

- Refusing such an API key when it is saved. The ticket leaves this to a product decision; PR 1748 adds it (BS-0319 to BS-0324).

### PR 1757

fix(opportunity): refuse API activation when an active opportunity shares an app

- PR: https://github.com/dimagi/commcare-connect/pull/1757 (merged 2026-11-17)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-3003

Stories: [BS-0540 to BS-0541](#stories-from-pr-1757)

### PR 1758

feat(opportunity): remove completed work export and status import

- PR: https://github.com/dimagi/commcare-connect/pull/1758 (merged 2026-11-17)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-3064
- Related: https://dimagi.atlassian.net/browse/CCCT-2883 (the pay rate change rules the import got around)
- Doc the PR updates: https://dimagi.atlassian.net/wiki/spaces/connect/pages/3062497315/Project+Delivery+Guide

Stories: [BS-0542 to BS-0543](#stories-from-pr-1758)

Not recorded:

- With automatic payment approval off, nothing approves completed work any more. `PAYMENTS.md` now says so, but as a result of the removal, not as a goal.
- The rule that work which has been invoiced or paid can't be rejected. The PR names it as part of CCCT-2883, which is not in this PR.

### PR 1759

fix(tests): stop test_get_task_units_for_app hitting a stale Redis cache

- PR: https://github.com/dimagi/commcare-connect/pull/1759 (merged 2026-11-17)
- Ticket: none linked

Stories: none. The PR only changes tests.

### PR 1723

feat: set up isolated databases for git worktrees

- PR: https://github.com/dimagi/commcare-connect/pull/1723 (merged 2026-11-17)
- Ticket: none linked

Stories: none. The PR only adds local development tooling (separate databases for git worktrees).

### PR 1754

fix(simulation): patch queue_message_bulk instead of the removed send_message_bulk

- PR: https://github.com/dimagi/commcare-connect/pull/1754 (merged 2026-11-17)
- Ticket: none linked

Stories: none. The PR only fixes the local simulation tooling and its test.

### PR 1749

fix(connect_id_client): queue bulk push notifications on ConnectID

- PR: https://github.com/dimagi/commcare-connect/pull/1749 (merged 2026-11-17)
- Ticket: none linked
- ConnectID's side of the change: https://github.com/dimagi/connect-id/pull/335

Stories: [BS-0544 to BS-0545](#stories-from-pr-1749)

Not recorded:

- Sending to more than 1,000 workers at once. ConnectID refuses such a request and the reminder task sends all inactive workers in one; the PR says this is not addressed.

### PR 1665

Seed local data by driving the real app code (2/2: steps and scenarios)

- PR: https://github.com/dimagi/commcare-connect/pull/1665 (merged 2026-11-17)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-2850

Stories: none. The PR only adds local development tooling (scenarios that build local data).

### PR 1739

Run pytest in parallel in CI and speed up the slowest tests

- PR: https://github.com/dimagi/commcare-connect/pull/1739 (merged 2026-11-16)
- Ticket: none linked

Stories: none. The PR only changes how tests run.

### PR 1752

Replace ConnectID web host in the production inventory

- PR: https://github.com/dimagi/commcare-connect/pull/1752 (merged 2026-11-16)
- Ticket: none linked

Stories: none. The PR only changes server deployment configuration.

### PR 1673

Close solicitations at their application deadline

- PR: https://github.com/dimagi/commcare-connect/pull/1673 (merged 2026-11-16)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-2631
- Spec the ticket links: https://github.com/dimagi/commcare-connect/pull/1263 (closed, not merged)

Stories: [BS-0546 to BS-0553](#stories-from-pr-1673)

Not recorded:

- The ticket and spec ask for a daily task. Product asked in the ticket for closing at the exact time shown to the user, and accepted whole-hour deadlines with an hourly task.
- The PR description says the task runs every minute. After review it was changed to hourly, and the code runs it hourly, so the hourly run is recorded.
- Showing the deadline in the user's timezone. Product mentions it in the ticket; the PR doesn't add it.

### PR 1733

fix: stop Celery eager-mode overrides leaking (unblocks celery 5.7 bump)

- PR: https://github.com/dimagi/commcare-connect/pull/1733 (merged 2026-11-16)
- Ticket: none linked

Stories: none. The PR only changes tests and the local simulation tooling.

### PR 1711

fix(audit): keep the review modal working across consecutive reviews

- PR: https://github.com/dimagi/commcare-connect/pull/1711 (merged 2026-11-16)
- Ticket: https://dimagi.atlassian.net/browse/CI-952

Stories: [BS-0554 to BS-0559](#stories-from-pr-1711)

Not recorded:

- What removed the popup's container on the reporter's machine. The PR suspects a browser extension and couldn't reproduce it.

### PR 1628

CCCT-2897: Rework worker progress dashboard cards

- PR: https://github.com/dimagi/commcare-connect/pull/1628 (merged 2026-11-13)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-2897
- Merged into this PR: https://github.com/dimagi/commcare-connect/pull/1646 (Max Connect Workers and payment units that cost nothing)
- Not read: the ticket's mockup (Claude Design)

Stories: [BS-0560 to BS-0596](#stories-from-pr-1628)

Not recorded:

- The ticket says the counts match the Services Delivered card. That card counts every visit, over-limit ones included, while this one counts deliveries. Product confirmed in the ticket that only pending, approved and rejected count, so the match is not recorded.
- The ticket describes the Today bar as the unit's deliveries today. Product then said it should show how close workers are to their daily limit, and the PR counts the way the limit is enforced. The later statement is recorded.
- The wording "Total limit exceeded" and "Limit exceeded". The ticket gives only "reached", and the author says over-limit deliveries aren't counted, so the page can't normally get there.
- An estimated date for the budget running out, and emails when a limit is near. Product called these out of scope.

### PR 1725

docs: add architecture decision records

- PR: https://github.com/dimagi/commcare-connect/pull/1725 (merged 2026-11-13)
- Ticket: none linked
- Adds `docs/adr/0001-database-trigger-change-history.md`

Stories: none. The PR only adds the ADR template, a skill and ADR-0001, which records an existing decision. No behaviour changed.

### PR 1732

fix(opportunity): order Deliver tab payment units by creation

- PR: https://github.com/dimagi/commcare-connect/pull/1732 (merged 2026-11-13)
- Ticket: none linked

Stories: [BS-0597 to BS-0598](#stories-from-pr-1732)

### PR 1664

Seed local data by driving the real app code (1/5: frame)

- PR: https://github.com/dimagi/commcare-connect/pull/1664 (merged 2026-11-13)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-2850

Stories: none. The PR only adds local development tooling, installed under local and test settings only.

### PR 1731

ci: review draft PRs on request with the review-draft label

- PR: https://github.com/dimagi/commcare-connect/pull/1731 (merged 2026-11-12)
- Ticket: none linked

Stories: none. The PR only changes the automated PR review workflow in CI.

### PR 1705

test(users): derive UserFactory email from the unique username

- PR: https://github.com/dimagi/commcare-connect/pull/1705 (merged 2026-11-12)
- Ticket: none linked

Stories: none. The PR only changes tests.

### PR 1729

refactor(opportunity): move worker views and tables into submodules

- PR: https://github.com/dimagi/commcare-connect/pull/1729 (merged 2026-11-12)
- Ticket: none linked

Stories: none. A refactor with no change in behaviour.

### PR 1728

refactor(opportunity): look up the invoice exchange rate once

- PR: https://github.com/dimagi/commcare-connect/pull/1728 (merged 2026-11-12)
- Ticket: none linked

Stories: none. A refactor with no change in behaviour.

### PR 1730

docs: call the product "Connect" rather than "CommCare Connect"

- PR: https://github.com/dimagi/commcare-connect/pull/1730 (merged 2026-11-12)
- Ticket: none linked

Stories: none. The PR only changes developer docs.

### PR 1727

docs: restructure the developer docs site and fix stale content

- PR: https://github.com/dimagi/commcare-connect/pull/1727 (merged 2026-11-12)
- Ticket: none linked

Stories: none. The PR only changes developer docs.

### PR 1724

refactor(opportunity): move invoice views, forms and tables into submodules

- PR: https://github.com/dimagi/commcare-connect/pull/1724 (merged 2026-11-12)
- Ticket: none linked

Stories: none. A refactor with no change in behaviour.

### PR 1722

docs: add Zensical developer docs site

- PR: https://github.com/dimagi/commcare-connect/pull/1722 (merged 2026-11-12)
- Ticket: none linked

Stories: none. The PR only adds the developer docs site.

### PR 1720

ci: add two-stage automated code review workflow

- PR: https://github.com/dimagi/commcare-connect/pull/1720 (merged 2026-11-12)
- Ticket: none linked

Stories: none. The PR only adds the automated PR review workflow in CI.

### PR 1718

refactor(opportunity): split models.py into a models package

- PR: https://github.com/dimagi/commcare-connect/pull/1718 (merged 2026-11-12)
- Ticket: none linked

Stories: none. A refactor with no change in behaviour.

### PR 1654

fix(program): handle invalid UUID in managed opportunity views

- PR: https://github.com/dimagi/commcare-connect/pull/1654 (merged 2026-11-11)
- Ticket: none linked
- Sentry issue the PR fixes (not read): COMMCARE-CONNECT-12H

Stories: [BS-0599](#stories-from-pr-1654)

### PR 1714

fix(opportunity): return 400 for invalid dates in invoice line items download

- PR: https://github.com/dimagi/commcare-connect/pull/1714 (merged 2026-11-11)
- Ticket: none linked
- Sentry issue the PR fixes (not read): COMMCARE-CONNECT-13Z

Stories: [BS-0600](#stories-from-pr-1714)

### PR 1682

ci(deploy): record each deploy as a GitHub deployment

- PR: https://github.com/dimagi/commcare-connect/pull/1682 (merged 2026-11-11)
- Ticket: https://dimagi.atlassian.net/browse/CI-690

Stories: [BS-0601 to BS-0604](#stories-from-pr-1682)

Not recorded:

- Moving Jira tickets to Done after a production deploy, which is what the ticket asks for. That is a Jira automation triggered by these records, outside this repository.
- Earlier production records stay active. GitHub does this; the PR doesn't choose it.

### PR 1707

fix(opportunity): renumber display_name migration to resolve leaf conflict

- PR: https://github.com/dimagi/commcare-connect/pull/1707 (merged 2026-11-10)
- Ticket: none linked

Stories: none. The PR only renumbers a migration.

### PR 1702

Move add visits JS to a static file, translate its strings, fix select-all

- PR: https://github.com/dimagi/commcare-connect/pull/1702 (merged 2026-11-10)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-2081
- Docs named in the PR (still accurate, not changed): https://dimagi.atlassian.net/wiki/spaces/connectpublic/pages/3146940926/Add+Budget+for+Connect+Workers and https://dimagi.atlassian.net/wiki/spaces/connectpublic/pages/3417244053/Connect+Workers+Report

Stories: [BS-0605 to BS-0607](#stories-from-pr-1702)

### PR 1701

fix(opportunity): protect HQ API keys and only accept the user's own

- PR: https://github.com/dimagi/commcare-connect/pull/1701 (merged 2026-11-10)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-2249

Stories: [BS-0608 to BS-0611](#stories-from-pr-1701)

Not recorded:

- For an opportunity created before this change, the first recorded key change doesn't name the key it replaced. The PR describes this as a limit of the audit history.

### PR 1685

build(deps): python-non-major group bump with fixes for allauth, DRF and DOT

- PR: https://github.com/dimagi/commcare-connect/pull/1685 (merged 2026-11-10)
- Ticket: none linked
- Replaces https://github.com/dimagi/commcare-connect/pull/1633 (closed), which holds the full review of the version bumps

Stories: [BS-0612 to BS-0613](#stories-from-pr-1685)

Not recorded:

- Account emails being sent on the new django-allauth version. The fix only keeps them working.
- Exact redirect URI matching in the new django-oauth-toolkit version. The PR lists it as something to check in QA, not as intended behaviour.

### PR 1703

Schedule production deploys on Mon/Wed/Fri

- PR: https://github.com/dimagi/commcare-connect/pull/1703 (merged 2026-11-10)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-2932
- Split out of https://github.com/dimagi/commcare-connect/pull/1634; the release notes half is https://github.com/dimagi/commcare-connect/pull/1704

Stories: [BS-0614 to BS-0623](#stories-from-pr-1703)

Not recorded:

- A waiting scheduled deploy and a waiting manual deploy can cancel each other, because GitHub keeps only one waiting run. The PR calls this a known limitation.
- Release notes as part of the scheduled deploy. The ticket puts them in a separate ticket.

### PR 1700

refactor(opportunity): require a program manager for the PM-only opportunity pages

- PR: https://github.com/dimagi/commcare-connect/pull/1700 (merged 2026-11-10)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-2249

Stories: [BS-0624 to BS-0627](#stories-from-pr-1700)

Not recorded:

- The fourth story comes from the ticket, where QA asked whether it was intended and the author confirmed it. The PR only names the delivering organization.

### PR 1645

CCCT-2768: worker-facing display names for payment and deliver units

- PR: https://github.com/dimagi/commcare-connect/pull/1645 (merged 2026-11-10)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-2768
- Mobile side: https://dimagi.atlassian.net/browse/CCCT-2875
- Bug found in QA and fixed in this PR: https://dimagi.atlassian.net/browse/CCCT-3039 (empty `payment_units` in the data export)
- Not read: the user testing notes, design doc and QA test plan (Google Docs and Sheets), the Figma designs and a Claude artifact linked from the ticket

Stories: [BS-0628 to BS-0638](#stories-from-pr-1645)

Not recorded:

- Showing deliver unit display names to workers. The PR says they aren't sent anywhere yet, pending what mobile needs.
- The ticket's stories about workers seeing their limits per visit type. They are for the mobile app (CCCT-2875).
- Translated display names. Product put them out of scope for this ticket.

### PR 1696

fix(ci): pass GITHUB_TOKEN to claude-code-action in dependabot review

- PR: https://github.com/dimagi/commcare-connect/pull/1696 (merged 2026-11-09)
- Ticket: none linked

Stories: none. The PR only fixes the Dependabot review workflow in CI.

### PR 1693

build(deps): bump actions/checkout from 4 to 7

- PR: https://github.com/dimagi/commcare-connect/pull/1693 (merged 2026-11-09)
- Ticket: none linked

Stories: none. A GitHub Action version bump with no intended change in behaviour.

### PR 1694

build(deps): bump actions/setup-node from 4 to 7

- PR: https://github.com/dimagi/commcare-connect/pull/1694 (merged 2026-11-09)
- Ticket: none linked

Stories: none. A GitHub Action version bump with no intended change in behaviour.

### PR 1695

build(deps): bump step-security/harden-runner from 2.21.0 to 2.22.4

- PR: https://github.com/dimagi/commcare-connect/pull/1695 (merged 2026-11-09)
- Ticket: none linked

Stories: none. A GitHub Action version bump with no intended change in behaviour.

### PR 1692

build(deps): bump anthropics/claude-code-action from 1.0.206 to 1.0.269

- PR: https://github.com/dimagi/commcare-connect/pull/1692 (merged 2026-11-09)
- Ticket: none linked

Stories: none. A GitHub Action version bump with no intended change in behaviour.

### PR 1662

Add work areas to an opportunity and sync group centre points to HQ

- PR: https://github.com/dimagi/commcare-connect/pull/1662 (merged 2026-11-06)
- Tickets: https://dimagi.atlassian.net/browse/CCCT-2954, https://dimagi.atlassian.net/browse/CCCT-2955
- Spec: https://github.com/dimagi/commcare-connect/pull/1593 (closed, not merged)
- Doc named in the PR (not updated yet): https://dimagi.atlassian.net/wiki/spaces/connectpublic/pages/3952410638/Microplanning+Setup
- Not read: the QA test plan (Google Sheets) linked from CCCT-2954

Stories: [BS-0639 to BS-0651](#stories-from-pr-1662)

Not recorded:

- The spec's overlap check (more than 5% of the smaller work area) and its check that a group stays in one ward. They are separate tickets and not in this PR.
- What clustering should do after work areas are added. The ticket's grooming note calls it unclear; the PR leaves the clustering and clear rules unchanged.
- The 30-second limit on bulk case updates to HQ. A reviewer asked about it and the author called it a judgement call.
- The local stand-in for CommCare HQ (`run_fake_hq`, `--fake-hq`). Developer tooling.

### PR 1608

dependabot review skill

- PR: https://github.com/dimagi/commcare-connect/pull/1608 (merged 2026-11-06)
- Ticket: none linked

Stories: none. The PR only adds a Dependabot review skill and the CI workflow that runs it.

### PR 1681

fix: show every option in the work area search dropdown

- PR: https://github.com/dimagi/commcare-connect/pull/1681 (merged 2026-11-06)
- Ticket: https://dimagi.atlassian.net/browse/CCCT-3035

Stories: [BS-0652](#stories-from-pr-1681)

### PR 1679

Add /up, /export/up and token-gated /status/ health checks

- PR: https://github.com/dimagi/commcare-connect/pull/1679 (merged 2026-11-05)
- Ticket: none linked
- Modelled on https://github.com/dimagi/connect-id/pull/331
- Doc added: `commcare_connect/health/README.md`

Stories: [BS-0653 to BS-0662](#stories-from-pr-1679)

### PR 1642

feat(reports): scheduled monthly Delivery Stats export email

- PR: https://github.com/dimagi/commcare-connect/pull/1642 (merged 2026-11-05)
- Ticket: https://dimagi.atlassian.net/browse/CI-1008
- Not read: the KPI sheet (Google Sheets) linked from the ticket

Stories: [BS-0663 to BS-0672](#stories-from-pr-1642)

Not recorded:

- An API endpoint for the same data. The ticket offers it as an alternative; the emailed export was chosen.

### PR 1622

Internal Features: manage Delivery Types

- PR: https://github.com/dimagi/commcare-connect/pull/1622 (merged 2026-11-05)
- Ticket: https://dimagi.atlassian.net/browse/CI-1014
- Built on https://github.com/dimagi/commcare-connect/pull/1613
- Not read: a Loom video linked from the ticket

Stories: [BS-0673 to BS-0681](#stories-from-pr-1622)

Not recorded:

- The PR description says the slug stays editable and that the edit popup warns about it. A later commit locks the slug after creation, and the code does so, so the lock is recorded.

### PR 1613

Internal Features: manage Primary Sectors

- PR: https://github.com/dimagi/commcare-connect/pull/1613 (merged 2026-11-05)
- Ticket: https://dimagi.atlassian.net/browse/CI-1014
- Not read: a Loom video and a QA test case (Google Sheets) linked from the ticket

Stories: [BS-0682 to BS-0691](#stories-from-pr-1613)

Not recorded:

- Moving other fields that only Django admin can edit to Internal Features. The ticket asks for it in general terms; PR 1622 does it for delivery types.

### PR 1680

fix(deploy): get inv django-settings working on production

- PR: https://github.com/dimagi/commcare-connect/pull/1680 (merged 2026-11-05)
- Ticket: none linked

Stories: none. The PR only fixes deploy tooling.

### PR 1672

Fix sample data generation and add Media

- PR: https://github.com/dimagi/commcare-connect/pull/1672 (merged 2026-11-05)
- Ticket: none linked

Stories: none. The PR only changes the local sample data command.

### PR 1512

Require a complete opportunity setup before inviting or activating

- PR: https://github.com/dimagi/commcare-connect/pull/1512 (merged 2026-11-05)
- Ticket: none linked
- Issue: https://github.com/dimagi/commcare-connect/issues/1401

Stories: [BS-0692 to BS-0695](#stories-from-pr-1512)

Not recorded:

- Making the end date required in the database, and repairing opportunities that already lack one. The PR leaves both out.
- The Android app handling a missing end date. The issue asks for it in the app's own repository.

### PR 1670

Harden signup and account mail against bots and mail bombing

- PR: https://github.com/dimagi/commcare-connect/pull/1670 (merged 2026-11-04)
- Ticket: none linked

Stories: [BS-0696 to BS-0706](#stories-from-pr-1670)

Not recorded:

- The doubled `To:` and the `Re:` subject in the complaint reports. The PR found nothing in Connect that produces them.

### PR 1676

chore(deploy): set HEALTH_CHECK_TOKENS from a secret for connect

- PR: https://github.com/dimagi/commcare-connect/pull/1676 (merged 2026-11-04)
- Ticket: none linked

Stories: none. The PR only adds a setting to the deploy configuration, which Connect doesn't read yet. PR 1679 adds the pages that use it.

### PR 1674

Add ConnectID SMS sender for Somalia numbers

- PR: https://github.com/dimagi/commcare-connect/pull/1674 (merged 2026-11-04)
- Ticket: https://dimagi.atlassian.net/browse/CI-1037
- ConnectID's side of the change: https://github.com/dimagi/connect-id/pull/330
- Doc named in the PR (doesn't list Somalia yet): https://dimagi.atlassian.net/wiki/spaces/connect/pages/3075801139/SMS+Enabled+Countries+for+Connect

Stories: [BS-0707](#stories-from-pr-1674)
