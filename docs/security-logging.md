# Security logging

Who tried to get in, what was refused, what changed on an account and who took data out is logged as
**security events**, one line each, by the `connect.security` logger (`commcare_connect/utils/security_log.py`).
They go to stdout with the rest of the logs, so in production they are in the CloudWatch log group of the
container that handled the request. The format and event names match
[ConnectID's](https://github.com/dimagi/connect-id/blob/main/docs/security-logging.md), so one search works
across both services.

```
WARNING 2026-12-03 10:02:11,431 connect.security security_event event=login_failed username=jdoe method=username route=/accounts/login/ ip=203.0.113.7 request_id=5d0c1e9a4b7f3a21
WARNING 2026-12-03 10:02:40,117 connect.security security_event event=permission_denied status=404 route=/a/<slug:org_slug>/opportunity/<slug:opp_id>/ org=acme opp_id=3eb3f5f2-7575-4ffb-b788-841013f20b6a actor_id=812 ip=203.0.113.7 request_id=9a41c07be3d25f68
INFO 2026-12-03 10:03:02,904 connect.security security_event event=data_exported export=generate_visit_export opportunity_id=41 route=/a/<slug:org_slug>/opportunity/download_export/<slug:task_id> org=acme actor_id=77 ip=198.51.100.4 request_id=c2d81f0a6be94375
```

The same fields are on the log record as `security_event`.

This is separate from the [audit history](audit-history.md), which records changes to data. Security events
record access: attempts, refusals and exports.

## Fields

| Field | Meaning |
|---|---|
| `event` | What happened. See the table below |
| `user_id` | The account the event is about, when it is known |
| `actor_id` | The signed-in caller, when there is one and it is not `user_id` |
| `username` | The username a failed login gave. It is what the caller sent, so it may match no account |
| `reason` | Why a DRF view refused the request: DRF's code (`not_authenticated`, `permission_denied`…) |
| `status` | The response status, where the event does not imply it |
| `route` | The URL pattern. Never the path |
| `org`, `opp_id` | The organization slug and opportunity ID in the URL, when the route has them |
| `ip` | The client's address |
| `request_id` | Random per request. Events from one request share it |

`route`, `org`, `opp_id`, `actor_id`, `ip` and `request_id` are only there for events logged while handling a
request, so not for a management command or a Celery task.

`actor_id` is missing from `health_check_denied`: `/status/` is an async view, where the signed-in user
cannot be loaded. Its callers are monitors with a token, not signed-in users.

`ip` is read the way allauth's rate limits read it: `ALLAUTH_TRUSTED_PROXY_COUNT` entries from the right of
X-Forwarded-For, so entries the client sent itself are ignored. It is only right while that setting matches the
number of proxies in front of the app; with fewer entries than the setting counts it is the nearest proxy's
address. Anything there that is not an IP address is logged as `?`.

## Events

Refusals and failures are WARNING. Things that succeeded are INFO.

| Event | Level | When |
|---|---|---|
| `login_failed` | WARNING | A username or email and password were refused: the login page, the admin login or the OAuth password grant. Has `username` (`method=username`), or for an email the `user_id` it belongs to, if any (`method=email`). A phone number typed as the username is not logged (`method=phone`); digits that are an account's username give its `user_id` instead |
| `login_succeeded` | INFO | A session was started, by password or through CommCare HQ. API calls authenticate on every request, so they do not log this |
| `logout` | INFO | A session was ended by its user |
| `oauth_token_issued` | INFO | An OAuth access token was issued, with the application's `client_id` |
| `auth_failed` | WARNING | A DRF view refused the caller's credentials or found none (401), and nothing more specific was logged |
| `permission_denied` | WARNING | An authenticated caller was refused. From a DRF view (403), with `auth`, the class that authenticated them. From a page or API that answers 404 so as not to reveal what exists, with `status=404` |
| `throttled` | WARNING | A DRF throttle refused the request (429) |
| `request_denied` | WARNING | Any other 401, 403 or 429 response, with its `status`: a CSRF failure, a view that raised `PermissionDenied`, an allauth rate limit |
| `health_check_denied` | WARNING | `/status/` was asked for with a missing or wrong token. The response is a 404 |
| `password_changed` | INFO | The user changed or set their password, or an admin changed it in the Django admin (`actor_id` is the admin) |
| `password_reset` | INFO | The password was replaced through the emailed reset link |
| `email_changed` | INFO | An email address on the account was `change=added`, `removed` or `changed`, by the user or in the Django admin |
| `data_exported` | INFO | Data about workers or their work was handed to the caller. `export` says what: the task that built a downloaded file, the `/export/` API view, or a name for a direct download |

Every 401, 403 and 429 response has at least one event. A 404 has one only when it stands for a refusal: the
organization, program and opportunity access decorators (`organization/decorators.py`), the export and import
ownership checks, an `/export/` API request for an opportunity, program or organization the caller is not a
member of, and a bad health check token. Any other 404 for something that does not exist has none.

The access decorators are the exception: they refuse a signed-in user the same way whether the organization,
program or opportunity in the URL is one they may not see or one that does not exist, so both are logged as
`permission_denied status=404`. A run of these from one `actor_id` over many ids is someone guessing ids.

`status=404` records how the check refused, not always what the browser received: the contact export status
page catches the refusal and answers 200 with a notice, because htmx would not swap in an error response.

`data_exported` is logged when the data leaves, not when an export is requested: on the download of a
generated file (`utils.celery.download_export_file`) and on each successful GET of an `/export/` API view
(`data_export.views.base.BaseDataExportView`), so a paged API export logs one event per page.

## What is never logged

Passwords, tokens, email addresses and phone numbers. Accounts are named by `user_id`.

A text field is only logged as given if it is a plain token (letters, digits and `_.:+-`, up to 64 characters). `@` is left out so that an email address is masked even if a caller passes one.
Anything else is logged as `?`, so a caller cannot forge a log line by putting a newline in a username.

The client IP is personal data. How long it is kept is the retention of the CloudWatch log groups.

## Adding an event

Add a name to `commcare_connect/utils/security_log.py` and call `log_security_event` where it happens:

```python
log_security_event(PASSWORD_CHANGED, logging.INFO, user_id=user.pk)
```

It finds the request by itself (`commcare_connect/utils/request_context.py`), so there is no request to pass in.
Add a row to the table above. Two cases have their own helper:

- A view that answers 404 to someone who may not see the object: call `log_denied_as_not_found()` just before
  raising it.
- A new export or download of worker data that does not go through `download_export_file` or
  `BaseDataExportView`: call `log_data_export("<name>", opportunity_id=...)` before returning the response.
