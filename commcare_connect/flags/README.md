# Release Toggles in Connect

Connect uses [django waffle](https://waffle.readthedocs.io/en/stable/) to manage feature release.

Waffle provides different tools to control access to a feature on the environment.

For now, features are being released directly to users so new switches & flags should be added only when necessary.

## Usage

Connect uses both [switches](https://waffle.readthedocs.io/en/stable/types/switch.html) and [flags](https://waffle.readthedocs.io/en/stable/types/flag.html).

- While _switches_ are used to turn a feature **on or off for everyone**, _flags_ are used to enable a feature for **specific users, groups, users meeting certain criteria** (such as being authenticated, or superusers).
- This allows for global releases, as well as targeted releases to specific users, organizations, opportunities, and/or programs.

## Expectations

- Switches and flags should be as **short-lived** as possible, existing through the release, but removed once the feature is out.
- All switches and flags should have a **detailed description** in the note field of the model, describing the feature they control.
- Exception: `delivery_stats_monthly_export` is a long-lived recipient list, not a release toggle. Its users receive the monthly Delivery Stats CSV email (managed from Internal Features → Delivery Stats Monthly Export). Don't remove it as a stale flag.

## Configuration Details

Switches and Flags are actual Django models and not just set in code.

They can be managed by users with required access

- by navigating to "Toggles & Switches" under "Internal Features"
- via Django Admin
- for `microplanning` on one opportunity only, through the microplanning API (see [Microplanning through the API](#microplanning-through-the-api))

### Switches

- switch names are added in the file `switch_names.py`
- use `switch_is_active` to check if switch is enabled
- to gate a whole view behind a switch, use waffle's `waffle_switch(NAME)` decorator (function views) or `WaffleSwitchMixin` with `waffle_switch = NAME` (class views); both 404 while the switch is off. List the mixin first among the view's bases so the 404 happens before any login or permission mixin redirects
- for new switches, they can be created prior to deploy via Django Admin or added via migration with the release. However, `WAFFLE_CREATE_MISSING_SWITCHES` is set to automatically add new switches to database when they are encountered in the codebase. Description should be added as a followup if created automatically.

### Flags

Connect uses a custom Flag model `commcare_connect.flags.models.Flag` to define its own entities for access

- flags names are added in the file `flag_names.py`
- in a request, use waffle's `flag_is_active(request, NAME)`. The custom `Flag.is_active()` adds Connect's checks to waffle's: the flag is also on when it is enabled for `request.opportunity`, that opportunity's program, or `request.org`
- outside a request, or for an object other than the current one, call `Flag.is_active_for(obj)` on the flag with an `Organization`, `Opportunity` or `Program`. It checks only that object, not the user
- for new flags, they **should** be created on the relevant environment prior to deploy via Django Admin or added via a migration with the release

## Microplanning through the API

Admins of an organization that manages an opportunity can turn microplanning on or off for it, so they don't have to ask for it on the Toggles page. `ALL_ORG_ACCESS` users can too. The admins of the organization running the opportunity can't. The endpoint is `/api/opportunities/<opportunity_id>/microplanning/`, which takes the opportunity's UUID. A signed-in session works as well as an OAuth token:

- `GET` answers `{"enabled": true}` or `{"enabled": false}`. A token needs the `read` scope.
- `PUT {"enabled": true}` or `PUT {"enabled": false}` turns microplanning on or off for the opportunity itself, and answers the same way as `GET`. A token needs the `write` scope. Repeating it is safe.
- `enabled` is true when the `microplanning` flag is on for everyone, or set on the opportunity or its program (`microplanning_enabled` in `microplanning/services.py`). So a `PUT {"enabled": false}` can answer `{"enabled": true}` when the program has the flag or it is on for everyone. Turn it off there on the Toggles page.
- A flag set on an organization or a user can also turn microplanning on, but `enabled` doesn't count it. Waffle checks the organization the caller is acting as: the one in the page's URL, or for the API the caller's own. So it is on for some callers and off for others.
- `enabled` must be JSON `true` or `false`. Strings such as `"off"` and the numbers 0 and 1 answer 400. A body that isn't JSON answers 415, because DRF reads a missing boolean in a form as false.
- Each change is logged at info level. Turning microplanning on creates the `microplanning` flag if it doesn't exist yet.

Because the API changes a flag's opportunities, the Toggles page refuses to save a flag whose opportunities changed after the page was opened. Reload the page and save again. Both sides lock the flag's row while they change it, so the check can't miss a change made at the same moment.
