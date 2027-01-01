# Connect Deployment

This folder contains the configuration and scripts for deploying Connect.

## Overview

Connect is deployed to AWS using Docker containers. The deployment is managed using [Kamal](https://kamal-deploy.org/), a Ruby-based deployment tool. Deploys use
Kamal 1.x (`~> 1.9.2`, pinned in `.github/workflows/deploy.yml`); much of the current Kamal documentation describes
Kamal 2, whose configuration differs.

Deploying commcare-connect uses the following tools:

- [Ansible](https://www.ansible.com/)

  - Setup of EC2 instances
  - Management of Docker container ENV files

- [Kamal](https://kamal-deploy.org/)

  - Deployment of Docker containers

- [1Password CLI](https://developer.1password.com/docs/cli/get-started/)

  - Some secrets are stored in 1Password and retrieved using the CLI

- [AWS CLI](https://aws.amazon.com/cli/)
  - Used to manage AWS resources

## Setup

### Kamal

(requires Ruby)

```bash
gem install kamal -v '~> 1.9.2'
```

### Ansible

This is only required if you need to update Django settings.

```bash
python3 -m pip install --user pipx
pipx install ansible
```

### 1Password CLI

See https://developer.1password.com/docs/cli/get-started/

Note: Do not use Flatpack or snap to install 1password CLI as these do not work with the SSH agent.

You will also need to update the 1Password configuration to allow it to access the SSH key:

_~/.config/1Password/ssh/agent.toml_

```toml
[[ssh-keys]]
vault = "Connect Tech"
```

See https://developer.1password.com/docs/ssh/agent for more details.

### AWS CLI

```bash
aws configure sso --profile commcare-connect
aws sso login --profile commcare-connect
```

Note: If you used a different profile name you will need to set the `AWS_PROFILE` environment variable to the profile name.

The servers are reached over SSH through AWS Systems Manager, using their EC2 instance IDs (see the inventory
files), so you also need the
[Session Manager plugin](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-install-plugin.html)
for the AWS CLI. Kamal and Ansible both set up the proxy themselves.

To test that SSH, 1Password and AWS are all working you can run (instance ID from `staging.inventory.yml`):

```bash
ssh -o ProxyCommand="aws ssm start-session --target %h --document-name AWS-StartSSHSession --parameters portNumber=%p" connect@i-08bbcc89fcb90b8c7
```

To `ssh` to an instance ID without passing `-o ProxyCommand` each time, add this to `~/.ssh/config`. Kamal and
Ansible don't need it.

```
Host i-*
     ProxyCommand sh -c "aws ssm start-session --target %h --document-name AWS-StartSSHSession --parameters 'portNumber=%p' --region us-east-1 --profile commcare-connect"
```

## Updating Django Settings

The Django settings are configured using the `deploy/roles/connect/templates/connect.docker.env.j2` file. The plain text
settings values are in `deploy/roles/connect/defaults/main.yml`, overridden per environment in the inventory files.
Secrets are stored in 1Password under the `Ansible Secrets - Staging` and `Ansible Secrets - Production` entries.

`HEALTH_CHECK_TOKENS` is set from the `health_check_tokens` secret, a list of tokens joined with commas; leaving the
secret out renders an empty value, which leaves the `/status/` health check pages open. See
`commcare_connect/health/README.md`.

`OIDC_RSA_PRIVATE_KEY` is set from the `oidc_rsa_private_key` secret, the PEM key that signs OpenID Connect ID tokens
for OAuth applications using RS256. Generate it with:

```bash
openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:4096
```

Paste the PEM into the secrets YAML as a block scalar (`oidc_rsa_private_key: |`). Docker env files can't hold
multi-line values, so the template writes each newline as a literal `\n` and Django converts them back.

Leaving the secret out stops RS256 applications getting ID tokens: an authorization-code request for the `openid`
scope returns `invalid_scope`. Grants that don't issue an ID token, such as the password grant used for
`/o/userinfo/`, still accept `openid`. Replacing the key invalidates ID tokens signed with the old one.

To update the Django settings:

```bash
inv django-settings
```

It prints the environment, shows a diff from an Ansible check-mode run, and asks before applying the changes.
Pass `--env production` for production; the default is staging.

## Deploy

Deploy through the [`Deploy` workflow](https://github.com/dimagi/commcare-connect/actions/workflows/deploy.yml) on
GitHub Actions. It authenticates to AWS with OpenID Connect rather than stored keys; see
[Use IAM roles to connect GitHub Actions to actions in AWS](https://aws.amazon.com/blogs/security/use-iam-roles-to-connect-github-actions-to-actions-in-aws/)
and
[Configuring OpenID Connect in Amazon Web Services](https://docs.github.com/en/actions/deployment/security-hardening-your-deployments/configuring-openid-connect-in-amazon-web-services).

It can also be run locally:

```bash
inv deploy
```

Deploys run through the `Deploy` GitHub Actions workflow also create a
[GitHub deployment](https://docs.github.com/en/rest/deployments/deployments) record for the `staging` or `production`
environment, pointing at the deployed commit, so the repository's Environments page shows what is running where. Local
`inv deploy` runs do not create one.

Migrations run once per deploy, in the Kamal `pre-deploy` hook (`.kamal/hooks/pre-deploy`). It runs
`migrate_multi` in a one-off container from the new image on the primary web host, before any new container starts.
If the migrations fail, the deploy stops and the running release keeps serving requests. The web containers
themselves run the image's default command, `/start`, which does not migrate. `kamal redeploy` and `kamal rollback`
also run the hook, and `kamal deploy --skip-hooks` skips it, so that deploy runs no migrations. A rollback runs the
older image's migrations, which are already applied, so it changes nothing: rollbacks never reverse migrations.

A deploy restarts the app containers only. Changes to Traefik's own arguments (`traefik.args` in
`config/deploy.yml`, such as the forwarded-header range it trusts) need the proxy restarted as well:

```bash
kamal traefik reboot -d <destination>
```

### Deploying to staging

The staging environment at [https://connect-staging.dimagi.com/](https://connect-staging.dimagi.com/) is connected
to the staging environment of CommCare HQ at [https://staging.commcarehq.org/](https://staging.commcarehq.org/).

Run `inv staging-add` on your branch to add it to the staging list. Staging rebuilds and deploys on its own; see
[Staging](#staging) for how it works.

### Scheduled deploys

The `Scheduled production deploy` workflow (`.github/workflows/scheduled-deploy.yml`) deploys `main` to production
every Monday, Wednesday and Friday at 12:00 UTC. GitHub sometimes starts scheduled runs a few minutes late. It takes
the same concurrency group as manual production deploys, so it waits for any deploy already running and none can start
until it finishes. A group holds one waiting run at most: if a manual production deploy is waiting at 12:00, the
scheduled run replaces it and the manual one is cancelled, and a manual deploy started while the scheduled run waits
cancels the scheduled one. Once it has the group, it checks `main` against the latest release and CI:

- **Nothing new since the latest release:** the run skips and posts an info message to the production deploy
  channel.
- **The latest release isn't in `main`'s history** (it has commits `main` doesn't, for example after `main` was reset):
  the run skips and posts a warning, so someone can decide whether to deploy by hand.
- **CI on `main` is still running:** the run waits up to 20 minutes for it to finish, then carries on as below. While
  it waits it holds the production deploy group, so a manual production deploy queues behind it.
- **CI on `main` failed, was still running after the wait, or hasn't run:** the run skips the deploy and posts a
  warning to the production deploy channel. It doesn't retry, and the next slot tries again.
- **The check itself fails** (for example a GitHub API error): the run skips and posts a warning.

The deploy is pinned to the commit that was checked, so anything merged while it runs waits for the next slot. To
retry a failed scheduled deploy, start a manual deploy or use **Re-run all jobs**. **Re-run failed jobs** reuses the
old commit without checking it again, so the deploy refuses to run when production already has something newer.

Every scheduled run posts to the production deploy channel. The deploy's own Slack messages show `(automatic)` for
these runs, and `(scheduled)` or `(adhoc)` for manual deploys. A slot with no message means the run never started (the
workflow is disabled, or GitHub dropped the schedule), it was cancelled while waiting for another deploy, or it
couldn't reach Slack.

To stop scheduled deploys, go to **Actions → Scheduled production deploy**, open the **⋯** menu and choose
**Disable workflow**. Choose **Enable workflow** in the same place to resume them. Nothing reminds you to turn it back
on. Manual deploys through the `Deploy` workflow keep working while the schedule is disabled.

## Accessing logs

The logs from the Docker containers are shipped to CloudWatch. To access them you will need to use the AWS console.

You can also view them using Kamal:

```bash
kamal app logs
```

See `kamal app logs --help` for more details.

## Staging

Staging runs the `autostaging` branch: `main` with every branch listed in
[`commcare-connect-staging.yml`](https://github.com/dimagi/staging-branches/blob/main/commcare-connect-staging.yml)
merged in. The `rebuild-staging` workflow rebuilds and deploys it when a listed branch gets a push or the list changes,
and removes branches from the list once they are merged to `main`. A git conflict, an error from `manage.py check`, or a
migration problem found by `makemigrations --check` (such as a model change without a migration) stops the
rebuild before `autostaging` is pushed; staging keeps its current version until the list builds again.

The failure is posted to the staging deploy Slack channel by `deploy/staging_report.py`, which names the branches that
likely caused it. For each one it mentions whoever started the branch (the author of its first commit not on `main`),
found in Slack by commit email (the bot token needs the `users:read.email` scope), or else shows the name from the
comment on the branch's line in the list.

To add your current branch (needs `gh` logged in with permission to run workflows in `dimagi/staging-branches`):

```bash
inv staging-add
```

It checks the branch is pushed, runs a trial build to catch conflicts, and puts a compatibility branch (one that merges
two listed branches) above the branches it contains. Options: `--branch <name>`, `--yes`, `--skip-trial`.

`deploy/rebuildstaging --no-push` runs the same build locally without pushing.

### Migration conflicts on staging

Two listed branches that add a migration to the same app conflict on that app's `max_migration.txt` (see
[Migrations](https://github.com/dimagi/commcare-connect/blob/main/README.md#migrations)). Resolve it in a
compatibility branch that keeps both migrations and joins them with a merge migration:

```bash
git checkout -b a+b a
git merge b                      # stops on <app>/migrations/max_migration.txt
git checkout --ours commcare_connect/<app>/migrations/max_migration.txt
./manage.py makemigrations <app> --merge --skip-checks   # also points max_migration.txt at the merge migration
git add commcare_connect/<app>/migrations/ && git commit --no-edit
```

The merge migration stays in the compatibility branch and never reaches `main`. Don't use `rebase_migration` here: it
renames one branch's migration, so staging's database would record a name that branch doesn't have.

### Deploy labels on PRs

`deploy.yml` labels PRs so reviewers can see where their code runs:

- **`deployed: staging`**: after each successful staging deploy, every open PR whose latest commit is in the deployed
  commit gets the label, and every other PR loses it, including PRs closed or merged since. A new commit on a PR
  removes the label straight away (`staging-label.yml`), since staging still runs the older commit; the deploy that
  follows the rebuild adds it back. PRs from forks keep it until that deploy.
- **`deployed: production`**: after each production deploy, every PR merged since the previous release gets the
  label. It is never removed.

Labelling never fails a deploy; a problem shows as a warning in the run.

### What starts a rebuild

Two repos take part. `dimagi/staging-branches` holds the branch list and the workflows that edit it.
`dimagi/commcare-connect` holds `rebuild-staging.yml`, which builds `autostaging`, and `deploy.yml`, which deploys it.

```mermaid
flowchart TD
    subgraph dev["Developer"]
        add["inv staging-add"]
        handedit["Edit commcare-connect-staging.yml<br/>by hand on main"]
        removeui["Run remove-connect-branch.yml<br/>from the Actions tab"]
        push["Push to a branch"]
        merge["Merge a PR into main"]
        manual["Run rebuild-staging.yml<br/>from the Actions tab"]
    end

    subgraph sb["dimagi/staging-branches"]
        addwf["add-connect-branch.yml<br/>adds the branch to the list"]
        removewf["remove-connect-branch.yml<br/>removes the branch from the list"]
        trigger["trigger-commcare-connect-rebuild.yml"]
    end

    subgraph cc["dimagi/commcare-connect: rebuild-staging.yml"]
        check{"push event:<br/>is the pushed branch listed?<br/>(main always is)"}
        merged{"Is it a push to main<br/>that merged a listed branch?"}
        skip["Stop: no rebuild"]
        dispatchremove["This run skips its rebuild.<br/>The remove-merged-branch job<br/>starts the removal instead"]
        rebuild["rebuild-staging job"]
    end

    add --> addwf
    addwf -- "list changed" --> trigger
    handedit -- "push to main" --> trigger
    removeui --> removewf
    removewf -- "list changed" --> trigger
    trigger -- "workflow_dispatch" --> rebuild
    manual -- "workflow_dispatch" --> rebuild

    push --> check
    merge --> check
    check -- "no" --> skip
    check -- "yes" --> merged
    merged -- "no" --> rebuild
    merged -- "yes" --> dispatchremove
    dispatchremove -- "reason=merge" --> removewf
```

The rebuild job itself, whichever way it started (see [When changes overlap](#when-changes-overlap) for how runs
queue). It calls `rebuild-staging-jobs.yml`, which splits the work into three jobs:

```mermaid
flowchart TD
    subgraph buildjob["build job: read-only token, no secrets"]
        build["Build autostaging: main + every listed branch<br/>(deploy/rebuildstaging --no-push)"]
        checks["manage.py check<br/>makemigrations --check"]
    end
    subgraph publishjob["publish job: can push and start workflows"]
        same{"Are autostaging's files identical<br/>to origin/autostaging?"}
        nodeploy["Stop: staging already runs this code"]
        deploy["Force-push autostaging,<br/>run deploy.yml for staging"]
    end
    subgraph reportjob["report job: has the Slack token"]
        slack["Post the failure to Slack<br/>(deploy/staging_report.py).<br/>Staging keeps its current version."]
    end

    build -- "ok" --> checks
    checks -- "ok: autostaging handed over as a git bundle" --> same
    same -- "yes" --> nodeploy
    same -- "no" --> deploy
    build -- "conflict or missing branch" --> slack
    checks -- "error" --> slack
    deploy -- "push or dispatch failed" --> slack
```

Only the `build` job runs the listed branches' code: `uv sync`, `manage.py check` and `makemigrations` all import it.
So that job gets a read-only token, keeps no credentials in `.git/config` and doesn't save the uv cache. The `publish`
and `report` jobs start on fresh runners and run only `main`'s code, so a listed branch can't reach the push token or
the Slack token.

| Case                                        | `staging-branches`                                                                        | `commcare-connect`                                                                                                  | Deploys?                           |
| ------------------------------------------- | ----------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------- | ---------------------------------- |
| `inv staging-add`                           | `add-connect-branch.yml` edits the list, then `trigger-commcare-connect-rebuild.yml` runs | `rebuild-staging.yml` (dispatch) rebuilds                                                                           | If the files changed               |
| Hand edit of the list on `main`             | `trigger-commcare-connect-rebuild.yml` runs on the push                                   | `rebuild-staging.yml` (dispatch) rebuilds                                                                           | If the files changed               |
| Run `remove-connect-branch.yml` by hand     | Edits the list, then `trigger-commcare-connect-rebuild.yml` runs                          | `rebuild-staging.yml` (dispatch) rebuilds                                                                           | If the files changed               |
| Push to a listed branch                     | Nothing                                                                                   | `rebuild-staging.yml` (push) rebuilds                                                                               | If the files changed               |
| Push to an unlisted branch                  | Nothing                                                                                   | `rebuild-staging.yml` (push) stops at `check-branch`                                                                | No                                 |
| Push to `main` that merges no listed branch | Nothing                                                                                   | `rebuild-staging.yml` (push) rebuilds, since `main` is always listed                                                | If the files changed               |
| Merge a listed branch into `main`           | `remove-connect-branch.yml` removes it, then `trigger-commcare-connect-rebuild.yml` runs  | Two runs of `rebuild-staging.yml`: the push run skips its rebuild and starts the removal; the dispatch run rebuilds | Once at most, if the files changed |
| Run `rebuild-staging.yml` by hand           | Nothing                                                                                   | `rebuild-staging.yml` (dispatch) rebuilds                                                                           | If the files changed               |

"If the files changed" compares the file tree of the new `autostaging` with `origin/autostaging`, not the commits,
because every build makes new merge commits. A rebuild that produces the code staging already runs does not deploy.
When a merged branch is removed, staging usually stays the same, since its code now comes in through `main`. It
deploys if `main` gained other commits since the last build, or if the merge resolved conflicts differently.

The workflows in `staging-branches` push with `GITHUB_TOKEN`, and a push made with that token starts no workflows. So
they start the next workflow with `workflow_dispatch` instead. For the same reason `rebuild-staging.yml` runs
`deploy.yml` itself after pushing `autostaging`.

### When changes overlap

Only the `rebuild-staging` job of `rebuild-staging.yml` has a concurrency group (`rebuild-staging`,
`cancel-in-progress: false`). It covers the `build`, `publish` and `report` jobs it calls as one unit. The `check-branch` and `remove-merged-branch` jobs have none, so they run straight away
even while a rebuild is in progress.

- One rebuild runs at a time, and a running rebuild is never cancelled.
- At most one rebuild waits. When another arrives, GitHub cancels the waiting one and queues the newest.
- Dropping a waiting rebuild loses nothing. A rebuild reads the list and checks out the branches when it starts, not
  when it was triggered, so the one that runs next builds everything that has landed by then.
- List edits are never dropped. `add-connect-branch.yml` and `remove-connect-branch.yml` in `staging-branches` don't
  queue, so every edit runs. If two edits run at the same time, both push to `main` and the second push is rejected.
  That workflow then fetches the new `main`, makes its edit again and pushes, up to 5 times.
- `deploy.yml` has its own group (`deploy-staging`, `cancel-in-progress: false`) that works the same way.

Example: a rebuild is running, someone merges a listed branch into `main`, and then someone adds another branch.

```mermaid
sequenceDiagram
    participant Dev as Developers
    participant Push as commcare-connect<br/>rebuild-staging.yml (push run)
    participant SB as staging-branches
    participant Queue as commcare-connect<br/>rebuild-staging job queue

    Note over Queue: Rebuild A is running
    Dev->>Push: Merge listed branch X into main
    Note over Push: check-branch finds X.<br/>The rebuild job is skipped, so nothing joins the queue.
    Push->>SB: remove-merged-branch dispatches remove-connect-branch.yml
    SB->>SB: Remove X from the list
    SB->>Queue: Dispatch run: rebuild B waits behind A
    Dev->>SB: inv staging-add Y runs add-connect-branch.yml
    SB->>SB: Add Y to the list
    SB->>Queue: Dispatch run: rebuild C replaces the waiting B
    Note over Queue: A finishes. C builds main (with X merged)<br/>plus the list without X and with Y.
```

There are two runs of `rebuild-staging.yml` here. The push run from the merge starts the removal and never queues a
rebuild. Rebuild B belongs to a later dispatch run, started after the removal has landed. So when C replaces B, the
removal has already happened and C includes it. If a list edit lands after C has started, its own rebuild queues
behind C and runs next.

## Setting up logical replication

Connect can replicate its database to a secondary PostgreSQL database (see `commcare_connect/multidb/`).

1. Create another PostgreSQL database, in a separate cluster.
2. Add `SECONDARY_DATABASE_URL` to the Django settings.
3. Enable replication on the default database, which requires a restart: `wal_level=logical`,
   `max_replication_slots=5` and `max_wal_senders=5`.
4. Create the table schemas in the secondary database with `./manage.py migrate_multi`.
5. Initialize replication with `./manage.py setup_logical_replication`.
