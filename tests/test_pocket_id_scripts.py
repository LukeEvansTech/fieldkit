"""The sign-in scripts' shared helper, run against a stand-in for curl."""

import subprocess
from pathlib import Path

LIB = Path(__file__).parent.parent / "deploy" / "pocket-id" / "lib.sh"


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
