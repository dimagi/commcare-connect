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
- through the API, for flags on opportunities only (see [Toggling flags through the API](#toggling-flags-through-the-api)). Some flags can also be toggled there by customers. Organizations and programs are set on the Toggles page or in Admin.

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

## Toggling flags through the API

The API turns flags on or off for one opportunity at a time. Organizations, programs and users are set on the Toggles page or in Django Admin.

Staff with `product_features_access` can toggle any flag on any opportunity. Other users can do so only where a rule in `CUSTOMER_RULES` (`flags/access.py`) allows it:

| Flag            | Who                                                                                                | Opportunities     |
| --------------- | -------------------------------------------------------------------------------------------------- | ----------------- |
| any             | users with `product_features_access`                                                               | any               |
| `microplanning` | admins of an org that manages the opportunity (not the org running it), and `all_org_access` users | those they manage |

`can_toggle` and `toggleable_flags` in `flags/access.py` read the same rules, so the list never offers something the toggle refuses. Changes go through `enable_flag` / `disable_flag` in `flags/services.py`, which log each change at info level. To let customers toggle another flag, add an entry to `CUSTOMER_RULES`.

The Toggles page saves a flag's whole opportunity list, so it refuses to save if the list changed after the page was opened (for example, through the API). Reload the page and save again. Both sides lock the flag's row while they change it, so the check can't miss a change made at the same moment.

### Endpoints

`GET /api/flags/` lists the flags the caller may toggle. `"opportunities": "any"` means any opportunity (staff, and `all_org_access` users for customer rules). Otherwise it lists the opportunities the caller may toggle it on, and whether it is on for each:

```json
[
  {
    "name": "microplanning",
    "opportunities": [
      { "id": "<opportunity_id>", "name": "Bednets 2027", "enabled": false }
    ]
  }
]
```

`PUT /api/flags/<name>/opportunities/<opportunity_id>/` with a JSON body turns a flag on or off, and `GET` shows it. Both answer in the same shape as the `PUT` body:

```json
{ "enabled": true }
```

- `enabled` says whether the flag is on for the opportunity: set on the opportunity itself, its program, its organization or its supervising organization (`flag_on_for_opportunity` in `flags/models.py`; the list endpoint uses it too). A `PUT` changes only the opportunity's own setting and answers the state after the change, so `{"enabled": false}` can answer `{"enabled": true}` when the flag comes from the program or an organization. Turn it off there on the Toggles page or in Admin. The flag's user and everyone settings depend on who is signed in, so `enabled` ignores them.
- `PUT` can be repeated safely; it answers 200 whether or not anything changed.
- A flag or opportunity the caller may not toggle, or that doesn't exist, answers 404. A customer-toggleable flag whose row doesn't exist yet counts as off, not missing.
- A body without a boolean `enabled` answers 400. The body must be JSON: other content types answer 415, because DRF reads a missing boolean in a form as false.
- Turning on a customer-toggleable flag (one in `CUSTOMER_RULES`) creates its row if it is missing. Other flags must already exist.
- OAuth tokens need the `write` scope for `PUT`, and `read` for `GET`.
