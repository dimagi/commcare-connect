# ADR-0016: API parity with the UI

**Status:** Proposed

**Author:** Charl Smit · **Created:** 2026-12-02

**Extends:** [ADR-0014](0014-one-access-model-for-ui-and-api.md), [ADR-0015](0015-shared-service-layer-for-ui-and-api.md)

## Context

Organizations need to automate their work in Connect and link it to their own systems. They can only automate actions that the API supports, and much of what the UI offers has no API today. A new gap opens each time a UI feature ships without an endpoint, and nothing in our process asks for one.

ADR-0014 gives the UI and the API one access model. ADR-0015 puts the rules in services that both call. Both assume the API will cover everything the UI does, but neither requires it.

## Decision

We will make every organization-facing action in the UI available through the API.

- An organization-facing action is anything an organization member can see or do in the UI under that organization. This covers both reading data and making changes.
- Worker-facing mobile flows ([ADR-0012](0012-worker-identity-connectid-and-hq.md)), staff-only pages, the Django admin and public pages are out of scope.
- A change that adds or changes an organization-facing UI action adds or changes the matching API endpoint in the same pull request.
- The UI view and the API endpoint call the same service and visibility function (ADR-0015) and grant the same access (ADR-0014).
- An endpoint returns the data a screen shows, not the screen's layout. Charts, filters and page structure need no endpoint of their own.
- A UI feature behind a waffle flag puts its endpoint behind the same flag.
- An existing gap is closed the next time its UI action changes. Other existing gaps are tracked in a backlog.

## Consequences

- Organizations can automate anything they can do by hand.
- Every UI change costs more, since it needs an endpoint, a serializer and tests.
- The API grows with the UI, so there is more to version, document and secure.
- Reviewers must check each UI change for its matching endpoint.
- Gaps that already exist stay open until their action changes or the backlog reaches them.

## Alternatives considered

- Ship the endpoint in a follow-up pull request — rejected because follow-ups slip and the gap stays open.
- Add endpoints only when a client asks — rejected because that is how the current gaps arose.
- Include worker mobile flows — rejected because they have their own app-facing API and identity model (ADR-0012).
