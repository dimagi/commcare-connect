# ADR-0017: Organization and contact sync API

**Status:** Proposed

**Author:** Manish Kangia · **Created:** 2026-12-25

**Extends:** [ADR-0014](0014-one-access-model-for-ui-and-api.md)

## Context

Connect is the master record of every organization in its network and their contacts. Other tools, such as Connect Labs, keep copies of those records. They sync by reading only what changed since their last sync, and call Connect with OAuth tokens issued to individual users.

An organization member can normally see only their own organizations. Syncing needs every organization and contact.

## Decision

We will:

- Sync organizations and contacts by `date_modified`, through the `modified_since` query parameter. Every change to an organization or contact must update `date_modified`, including bulk `update()` calls.
- Identify organizations externally by their integer `id`, which is never reused. Exports also carry the `slug` for people to recognise; it never changes, but a deleted organization's slug can be given to a new one. A merge deletes the source organization and is recorded as an `OrganizationMerge` row holding the source's id, slug and name and the target's id and slug.
- Let a user read and change every organization and contact through the API only if they hold the permission that already grants that access in the UI, `llo_directory_management_access`, and tell clients so through the `has_llo_directory_management_access` OpenID Connect claim. The token's scopes limit each call (ADR-0014).

## Consequences

- A bulk update that does not set `date_modified` makes clients miss the change silently.
- Clients pass the start time of their previous sync, less a margin, as `modified_since`, because rows can commit after rows stamped later.
- Deletions other than merges, such as through the Django admin, are not reported, so clients reconcile with an occasional full sync.
- Renaming an organization never breaks a client's link to it.
- A user who can read every organization through the API can also edit them, unless their token lacks the `write` scope.

## Alternatives considered

- Clients fetch every record on every sync — rejected because the cost grows with the number of organizations and hides what changed.
- Identify organizations by `slug`, as older exports do — rejected because a deleted organization's slug can be reused.
- Add a separate read-only permission — rejected because token scopes already stop a read-only token from writing, and it is one more permission to grant.
