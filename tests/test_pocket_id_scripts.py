"""The sign-in scripts and their shared helper, run against stand-ins for curl and op."""

import json
import subprocess
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).parent.parent / "deploy" / "pocket-id"
LIB = SCRIPTS / "lib.sh"

# Pocket ID with one client, kept in the file `client` beside this stand-in for curl
POCKET_ID = """#!/usr/bin/env bash
client="$(dirname "$0")/client"
while [ $# -gt 0 ]; do
  case $1 in
    -o) out=$2; shift ;;
    -X) method=$2; shift ;;
    --data-binary) body=${2#@}; shift ;;
  esac
  url=$1
  shift
done
code=200
case "$method $url" in
  *"/user-groups?search="*) echo '{"data": [{"id": "g", "name": "personal"}]}' >"$out" ;;
  */secrets | */allowed-user-groups) echo '[]' >"$out" ;;
  DELETE*) : >"$out" ;;
  GET*) cat "$client" >"$out" 2>/dev/null || code=404 ;;
  PATCH*) jq -s '.[0] * .[1]' "$client" "$body" >"$out" && cp "$out" "$client" ;;
  *) cp "$body" "$client" && cp "$body" "$out" ;;
esac
printf %s "$code"
"""

# 1Password with one item: the last field of the template it was made from
ONE_PASSWORD = """#!/usr/bin/env bash
item="$(dirname "$0")/item"
case "$*" in
  *--template*) jq '.fields[-1]' "${@: -1}" >"$item" ;;
  *--fields*) cat "$item" ;;
  *) exit 1 ;;
esac
"""

MAKES_A_CLIENT = [
    ("onboard.sh", "app", "personal"),
    ("phone-client.sh", "app-ios", "personal", "app://callback"),
    ("agent-client.sh", "agent-app"),
]


def run(tmp_path, curl, script):
    """Source lib.sh with `curl` as the body of a fake curl, then run `script`."""
    fake = tmp_path / "curl"
    # like curl, it leaves an (empty) file where -o points; `all` is every argument
    writes = 'all="$*"; while [ $# -gt 0 ]; do [ "$1" = -o ] && : >"$2"; shift; done'
    fake.write_text(f"#!/usr/bin/env bash\n{writes}\n{curl}\n")
    fake.chmod(0o755)
    key = tmp_path / "key"
    key.write_text("k")
    env = {
        "PATH": f"{tmp_path}:/usr/bin:/bin",
        "APP_DOMAIN": "example.test",
        "POCKET_ID_KEY_FILE": str(key),
    }
    return subprocess.run(
        ["bash", "-c", f"set -o errexit -o nounset -o pipefail\n. {LIB}\n{script}"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_an_answer_cut_short_is_a_failure(tmp_path):
    # curl printed the 200 it saw, then gave up before the body was whole
    done = run(
        tmp_path,
        "printf 200; exit 28",
        "old=$(api GET /admin/clients/a/secrets | cat); echo reached",
    )
    assert done.returncode != 0
    assert "reached" not in done.stdout


def test_one_failed_delete_fails_the_run(tmp_path):
    curl = 'case "$all" in *secrets/bad*) printf 500 ;; *) printf 204 ;; esac'
    done = run(tmp_path, curl, "drop_secrets app bad good")
    assert done.returncode != 0
    assert done.stdout == "deleted old secret good\n"
    assert run(tmp_path, curl, "drop_secrets app good").returncode == 0


def run_script(tmp_path, command):
    """Run one of the scripts, and return the finished process and the client it left."""
    for name, text in (("curl", POCKET_ID), ("op", ONE_PASSWORD)):
        fake = tmp_path / name
        fake.write_text(text)
        fake.chmod(0o755)
    key = tmp_path / "key"
    key.write_text("k")
    env = {
        "PATH": f"{tmp_path}:/usr/bin:/bin",
        "APP_DOMAIN": "example.test",
        "POCKET_ID_KEY_FILE": str(key),
        "OP_VAULT": "vault",
    }
    done = subprocess.run(
        ["bash", str(SCRIPTS / command[0]), *command[1:]],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return done, json.loads((tmp_path / "client").read_text())


@pytest.mark.parametrize("command", MAKES_A_CLIENT, ids=lambda command: command[0])
def test_a_new_client_has_device_code_set_to_false(tmp_path, command):
    _, client = run_script(tmp_path, command)
    assert client["id"] == command[1]
    assert client["deviceCodeEnabled"] is False


@pytest.mark.parametrize(
    "command",
    [*MAKES_A_CLIENT, ("restrict.sh", "app", "personal")],
    ids=lambda command: command[0],
)
def test_an_existing_client_gets_device_code_set_to_false(tmp_path, command):
    stored = {"id": command[1], "deviceCodeEnabled": True}
    (tmp_path / "client").write_text(json.dumps(stored))
    _, client = run_script(tmp_path, command)
    assert client["deviceCodeEnabled"] is False


@pytest.mark.parametrize("script", ["onboard.sh", "restrict.sh"])
def test_a_merge_patch_keeps_the_fields_it_does_not_name(tmp_path, script):
    stored = {"id": "app", "pkceEnabled": False, "callbackURLs": ["https://app/own"]}
    (tmp_path / "client").write_text(json.dumps(stored))
    _, client = run_script(tmp_path, (script, "app", "personal"))
    assert client == stored | {
        "requiresReauthentication": False,
        "isGroupRestricted": True,
        "deviceCodeEnabled": False,
    }


def test_the_phone_script_shows_the_stored_device_code_flag(tmp_path):
    done, _ = run_script(tmp_path, MAKES_A_CLIENT[1])
    said, shown = done.stdout.split("\n", 1)
    assert said == "client app-ios created"
    assert json.loads(shown)["deviceCodeEnabled"] is False


CHANGES_A_TIER = [*MAKES_A_CLIENT[:2], ("restrict.sh", "app", "personal")]
NOTICE = "Sign-ins made before this may keep working until they expire."


def store_client(tmp_path, command, group, restricted=True):
    """Store the client that `command` names, limited to `group` unless `restricted` is false."""
    stored = {
        "id": command[1],
        "isGroupRestricted": restricted,
        "allowedUserGroups": [{"id": group, "name": group}],
    }
    (tmp_path / "client").write_text(json.dumps(stored))


@pytest.mark.parametrize("command", CHANGES_A_TIER, ids=lambda command: command[0])
def test_a_change_of_tier_says_what_it_leaves(tmp_path, command):
    store_client(tmp_path, command, "other")
    done, _ = run_script(tmp_path, command)
    assert f"the tier of {command[1]} changed. {NOTICE}" in done.stderr
    assert "Sign out everywhere" in done.stderr
    assert NOTICE not in done.stdout


@pytest.mark.parametrize("command", CHANGES_A_TIER, ids=lambda command: command[0])
def test_a_client_open_to_every_group_before_gets_the_notice(tmp_path, command):
    store_client(tmp_path, command, "g", restricted=False)
    done, _ = run_script(tmp_path, command)
    assert NOTICE in done.stderr


@pytest.mark.parametrize("command", CHANGES_A_TIER, ids=lambda command: command[0])
def test_a_client_already_in_the_tier_gets_no_notice(tmp_path, command):
    store_client(tmp_path, command, "g")
    done, _ = run_script(tmp_path, command)
    assert "note:" not in done.stderr


@pytest.mark.parametrize("command", MAKES_A_CLIENT, ids=lambda command: command[0])
def test_a_new_client_gets_no_notice(tmp_path, command):
    done, _ = run_script(tmp_path, command)
    assert "note:" not in done.stderr


def test_the_notice_leaves_the_json_as_it_was(tmp_path):
    restrict = ("restrict.sh", "app", "personal")
    store_client(tmp_path, restrict, "other")
    done, _ = run_script(tmp_path, restrict)
    # the stand-in keeps the groups it was given at the start
    assert json.loads(done.stdout) == {
        "id": "app",
        "name": None,
        "isGroupRestricted": True,
        "requiresReauthentication": False,
        "groups": ["other"],
    }
    phone = MAKES_A_CLIENT[1]
    store_client(tmp_path, phone, "other")
    done, _ = run_script(tmp_path, phone)
    said, shown = done.stdout.split("\n", 1)
    assert said == "client app-ios updated"
    assert set(json.loads(shown)) == {
        "id",
        "isPublic",
        "pkceEnabled",
        "callbackURLs",
        "isGroupRestricted",
        "requiresReauthentication",
        "deviceCodeEnabled",
        "groups",
    }


ACCEPTED = """\
next: list agent-app where the gateway checks tokens; no app accepts it until its ID is listed there
listing it in a place that apps share makes every one of those apps accept it, not just one
"""


@pytest.mark.parametrize("known", [False, True], ids=["new", "existing"])
def test_the_agent_script_says_where_to_list_the_client(tmp_path, known):
    command = MAKES_A_CLIENT[2]
    if known:
        store_client(tmp_path, command, "g")
    done, _ = run_script(tmp_path, command)
    assert done.stdout.endswith(f"readback matches\n{ACCEPTED}")
    assert done.stderr == ""
    stored = json.loads((tmp_path / "item").read_text())["value"]
    assert stored
    assert stored not in done.stdout


def test_deleting_an_agent_client_says_only_that(tmp_path):
    store_client(tmp_path, MAKES_A_CLIENT[2], "g")
    done, _ = run_script(tmp_path, ("agent-client.sh", "--delete", "agent-app"))
    assert done.stdout == "client agent-app deleted\n"
    assert done.stderr == ""
