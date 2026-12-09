"""Useful tasks for use when developing CommCare Connect.

This uses the `Invoke` library."""

import re
from functools import partial
from pathlib import Path

from invoke import Context, Exit, call, task

PROJECT_DIR = Path(__file__).parent


@task
def docker(c: Context, command):
    """Run docker compose"""
    if command == "up":
        c.run("docker compose -f docker-compose.yml up -d")
    elif command == "down":
        c.run("docker compose -f docker-compose.yml down")
    else:
        raise Exit(f"Unknown docker command: {command}", -1)


@task(pre=[call(docker, command="up")])
def up(c: Context):
    """Run docker compose [up]"""
    pass


@task(pre=[call(docker, command="down")])
def down(c: Context):
    """Run docker compose [down]"""
    pass


@task
def translations(c: Context):
    """Make Django translations"""
    c.run("python manage.py makemessages --all --ignore node_modules --ignore venv")
    c.run("python manage.py makemessages -d djangojs --extension js,ts --all --ignore node_modules --ignore venv")
    c.run("python manage.py compilemessages")


@task
def build_js(c: Context, watch=False, prod=False):
    """Build the JavaScript and CSS assets"""
    if prod:
        if watch:
            print("[warn] Prod build can't be watched")
        c.run("npm run build")
    else:
        extra = "-watch" if watch else ""
        c.run(f"npm run dev{extra}")


@task
def celery(c: Context, beat=True, loglevel="info"):
    """Run a Celery worker, with the beat scheduler unless --no-beat is given.

    Set CELERY_TASK_ALWAYS_EAGER=False in .env, or tasks run inside the request and never reach the worker."""
    beat_flag = " -B" if beat else ""
    c.run(f"uv run celery -A config.celery_app worker{beat_flag} -l {loglevel}", pty=True)


@task
def duplicate_code_report(c: Context, base="origin/main"):
    """Report duplicate code this branch adds, compared with where it branched off BASE"""
    merge_base = c.run(f"git merge-base HEAD {base}", hide=True).stdout.strip()
    result = c.run(
        f"uv run jscpd commcare_connect --baseline-from-ref {merge_base} --fail-on-new-clones 0",
        hide=True,
        warn=True,
    )
    output = result.stdout + result.stderr
    if re.search(r"Found \d+ clones", output):
        print("\n".join(_new_clone_report(output=output)))
    else:
        print(output)
    if result.failed:
        raise Exit(code=result.exited)


def _new_clone_report(output):
    """Keep each new clone (the [NEW] line and its two location lines) and the summary lines."""
    lines = output.splitlines()
    report = []
    for index, line in enumerate(lines):
        if "[NEW]" in line:
            report.extend(lines[index : index + 3])
        elif re.search(r"Found \d+ clones|new clones", line):
            report.append(line)
    return report


@task
def setup_ec2(c: Context, env="staging", verbose=False, diff=False):
    run_ansible(c, env=env, verbose=verbose, diff=diff)

    kamal_cmd = f"kamal env push -d {env}"
    if verbose:
        kamal_cmd += " -v"
    with c.cd(PROJECT_DIR / "deploy"):
        c.run(kamal_cmd)


@task
def django_settings(c: Context, env="staging", verbose=False):
    """Preview and then update the Django settings file on prod servers"""
    print(f"Environment: {env}\n")
    settings_ansible = partial(
        run_ansible, c, env=env, tags="django_settings", verbose=verbose, diff=True, user="connect", become=False
    )
    settings_ansible(check=True)
    val = input(f"\nThat was a preview. Apply these changes to {env}? [y/N] ")
    if val.lower() != "y":
        print("No changes made.")
        return

    settings_ansible()
    print("\nSettings updated. A re-deploy is required to have the services use the new settings.")
    val = input("Do you want to re-deploy the Django services? [y/N] ")
    if val.lower() == "y":
        deploy(c, env=env)


@task
def restart_django(c: Context, env="staging", verbose=False, diff=False):
    """Restart the Django server on prod servers"""
    run_ansible(c, play="utils.yml", env=env, tags="restart", verbose=verbose, diff=diff)


@task
def run_ansible(
    c: Context,
    play="play.yml",
    env="staging",
    tags=None,
    verbose=False,
    diff=False,
    user="ubuntu",
    become=True,
    limit=None,
    check=False,
):
    ansible_cmd = f"ansible-playbook {play} -i {env}.inventory.yml"
    if tags:
        ansible_cmd += f" --tags {tags}"
    if verbose:
        ansible_cmd += " -v"
    if diff:
        ansible_cmd += " -D"
    if user:
        ansible_cmd += f" -u {user}"
    if become:
        ansible_cmd += " -b"
    if limit:
        ansible_cmd += f" --limit {limit}"
    if check:
        ansible_cmd += " --check"

    # Staging and production share inventory hostnames (web0), and facts are cached by hostname,
    # so a shared cache would hand one environment's facts (e.g. its Python path) to the other.
    fact_cache = {"ANSIBLE_CACHE_PLUGIN_CONNECTION": f"~/.ansiblecache/{env}"}
    with c.cd(PROJECT_DIR / "deploy"):
        c.run(ansible_cmd, env=fact_cache)


@task
def deploy(c: Context, env="staging"):
    """Deploy the app to prod servers"""
    with c.cd(PROJECT_DIR / "deploy"):
        c.run(f"kamal deploy -d {env}")
