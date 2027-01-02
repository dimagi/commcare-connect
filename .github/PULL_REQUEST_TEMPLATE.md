## Product Description

<!-- Where applicable, describe user-facing effects and include screenshots. -->

## Technical Summary

<!--
    Provide a link to any tickets, design documents, and/or technical specifications
    associated with this change. Describe the rationale and design decisions.
-->

## Documentation

<!--
    Required for user-facing changes. Link the Confluence pages this change makes out of date
    and say whether they are updated yet. Include pages linked on the ticket that turned out not
    to need changes. Write "None" if no Confluence page is affected.
-->

## Safety Assurance

### Safety story

<!--
Describe how you became confident in this change, such as
local testing, why the change is inherently safe, and/or plans to limit the blast radius of a defect.

In particular consider how existing data may be impacted by this change.
-->

### Automated test coverage

<!-- Identify the related test coverage and the tests it would catch -->

### QA Plan

<!--
- Describe QA plan that along with automated test coverages proves this PR is regression free
- Link to QA Ticket
-->

### Deployment

<!--
    Think about whether merging this to main is enough to ship it safely.
    Does it need a config value set, a management command run, a feature flag
    created, a migration applied out of band, or a coordinated release with
    another service?
    If it adds a migration, check it against docs/migrations.md.
-->

- [ ] This PR can be deployed: any required configuration, commands, or other manual steps required before this PR can be deployed are done.

### Labels & Review

<!--
    Draft PRs aren't reviewed automatically. Add the `review-draft` label to get the
    automated review on a draft; see "AI Review Integration" in pr_guidelines.md.
-->

- [ ] The set of people pinged as reviewers is appropriate for the level of risk of the change
