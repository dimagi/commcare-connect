# Migrations

How to write a migration that deploys safely, and how to recover when one fails. Adapted from CommCare HQ's
[Migrations in Practice](https://github.com/dimagi/commcare-hq/blob/master/docs/migrations_in_practice.rst), which has
more background.

## The old release runs on your new schema

Migrations run once per deploy, before any new container starts
([deploy/README.md](https://github.com/dimagi/commcare-connect/blob/main/deploy/README.md)). Until each host has
switched over, the previous release keeps serving requests and running Celery tasks against the migrated database.
That means:

- **Every migration has to work with both releases.** The old code must still be able to read and write every table.
- **The old code can write rows after your data migration has finished.** Plan for rows it missed.
- **Rollbacks never reverse migrations.** After a rollback, the old code stays on the new schema.
- **A failed migration stops the deploy.** The old release keeps running, but any migrations that finished stay applied.
- **A slow migration holds up the deploy**, and can lock a table that the live site is using.

## Recipes

### Add a column

A nullable column, or one with a database default, is safe in one deploy. Don't add a required column with only a
Python `default`: Django drops the default from the database afterwards, so inserts from the old code fail. Use
`db_default`:

```python
field=models.BooleanField(default=False, db_default=False)
```

### Add a unique column to an existing table

`UUIDField(default=uuid4, unique=True)` gives every existing row the same value, so the migration fails. Add the
column as nullable, fill it, then make it unique (`opportunity/migrations/0098_*` and `0099_*`).

### Remove a column or table

This takes two deploys, because the old code still selects the column:

1. Remove the field from the code. In the migration, remove it from Django's state only, and give a required column a
   database default, since the new code no longer fills it in (`opportunity/migrations/0154_*`).
2. Once that release is in production, drop the column (`0155_*`).

### Rename a column

Avoid it if you can. To keep the database name, change the field name and set `db_column`. To change the database name
too, add the new column, write to both, backfill, switch reads over, then remove the old column as above.

### Add an index or constraint to a large table

A plain `AddIndex` blocks writes while it builds. On a large table such as `UserVisit`, `CompletedWork`,
`OpportunityAccess` or `Payment`, use `AddIndexConcurrently` with `atomic = False`, in a migration of its own
(`opportunity/migrations/0164_*`). `makemigrations` generates `AddIndex`, so change it by hand.

For a check constraint, use `AddConstraintNotValid`, then `ValidateConstraint` in a later migration. Before adding a
unique constraint, make sure neither the existing rows nor the old code break it.

### Backfill data

- **Small tables:** use a `RunPython` migration. Read with `.iterator()` and write in batches.
- **Large tables:** use a management command, run after the deploy, so the deploy doesn't wait for it. Make it safe to
  stop and run again: select only the rows that still need work.
- **Get models from `apps.get_model` and copy the logic in.** A migration that imports app code, or calls a management
  command, breaks when that code changes (see [Code organization](code-organization.md)).
- **Catch the rows written during the deploy.** Run the backfill again afterwards. `0163_*` and the
  `backfill_pay_rates` command do this.
- **Don't rely on the backfill in the same release.** Ship the code that needs every row filled in the next deploy, or
  make it cope with empty values.

## The secondary database

Production also has a secondary database, which Superset reads. Migrations run on both, but rows reach the secondary
through replication.

- **Operations that write rows need `hints={"run_on_secondary": False}`**, or the secondary gets the change twice. A
  check makes you set a hint on `RunPython`. Nothing checks `RunSQL`, so remember it there.
- **A new model isn't replicated until someone adds it.** If Superset needs it, add it to `REPLICATION_ALLOWED_MODELS`
  in `commcare_connect/multidb/constants.py`, and ask someone with production access to run
  `setup_logical_replication` after the deploy.

## When two branches add a migration to the same app

Each app's migrations form a single chain. [django-linear-migrations](https://github.com/adamchainz/django-linear-migrations)
keeps the name of the app's latest migration in `<app>/migrations/max_migration.txt`, and `makemigrations` updates
that file for you; commit it with the migration. When two branches each add a migration to the same app, both change
that file, so the second branch gets a merge conflict instead of merging cleanly and leaving `main` with two leaf
migrations.

When rebasing your branch on `main`, or merging `main` into it, stops on a conflict in `max_migration.txt`:

```bash
./manage.py migrate <app> <your-migration's-parent>  # only if your migration is applied to your local database
./manage.py rebase_migration <app>                   # renumbers your migration to follow main's and fixes the file
git add commcare_connect/<app>/migrations/
git rebase --continue                                # or `git commit` for a merge
```

`rebase_migration` refuses to move a migration your local database has applied, which is why you reverse it first.
A rebase replays your commits one at a time, so a branch with several migrations in one app stops once per
migration; run `rebase_migration` at each stop. If one commit adds several migrations to the same app, or you are
merging and your branch has several, move them by hand: rename each file, point its `dependencies` at the migration
before it, and put the last one's name in `max_migration.txt`.

`./manage.py check` fails on a missing or stale `max_migration.txt` and on two leaf migrations. `runserver` and CI
run it too. The app is installed under the local and test settings only.

On staging, use a compatibility branch with a merge migration instead (see "Migration conflicts on staging" in
[deploy/README.md](https://github.com/dimagi/commcare-connect/blob/main/deploy/README.md)).

## When a migration fails in a deploy

The site is still running on the old release, so there is time to look. Find the error in the deploy's log. The
migrations run on the two databases separately, so check both with `showmigrations`.

An ordinary migration rolls back completely: fix it and deploy again. One with `atomic = False` can stop halfway.

A failed `AddIndexConcurrently` leaves an invalid index behind, and the next attempt fails because the name is taken.
List invalid indexes:

```sql
SELECT indexrelid::regclass FROM pg_index WHERE NOT indisvalid;
```

An index that is still being built also shows up here, so make sure no build is running. Then drop the index, on each
database that has it, and deploy again:

```sql
DROP INDEX CONCURRENTLY IF EXISTS <index_name>;
```

## Before you ask for review

- Does the old release still work on the new schema?
- What happens to rows written during the deploy?
- How many rows does it touch or lock in production?
- Does anything that writes rows have the `run_on_secondary` hint?
- Does anyone need to run something after the deploy? If so, say so under **Deployment** in the PR.
