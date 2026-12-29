"""myapp command line.

python -m myapp serve                 # web UI on :8080 plus the scheduled sweeps
python -m myapp sweep [--no-notify]   # one sweep now
python -m myapp load owned FILE       # replace what is owned from a JSON file
python -m myapp load profile FILE     # replace the taste profile from a JSON file
python -m myapp push-phones           # the phones registered for alerts; sends nothing
python -m myapp push-forget DEVICE    # remove one, by the characters push-phones shows
python -m myapp push-test             # one test alert to every registered phone
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from fieldkit import logs, push

from . import config, imports, sweep
from .db import open_db


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="myapp")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve")
    sub.add_parser("sweep").add_argument("--no-notify", action="store_true")
    sub.add_parser("push-phones")
    sub.add_parser("push-forget").add_argument("device")
    sub.add_parser("push-test")
    ld = sub.add_parser("load")
    ld.add_argument("kind", choices=imports.KINDS)
    ld.add_argument("file", type=Path)
    a = ap.parse_args(argv)
    logs.setup()
    s = config.load()
    db = open_db(s.common.db_path)

    if a.cmd == "serve":
        import uvicorn  # pylint: disable=import-outside-toplevel

        from .web import create_app  # pylint: disable=import-outside-toplevel

        app = create_app(s, db, start_scheduler=True)
        port = int(os.environ.get("PORT", "8080"))
        uvicorn.run(app, host=s.bind_address, port=port, log_config=None)  # logs.setup's
        return 0
    if a.cmd == "push-phones":
        print(push.listing(db, s.common.timezone))
        return 0
    if a.cmd == "push-forget":
        said = push.forget_device(db, a.device)
        print(said)
        return 0 if said == "removed" else 1
    if a.cmd == "push-test":
        results = push.test(db, s.common)
        print(push.report(results))
        if not results:  # none is registered, or a phone is and nothing was sent to it
            return 1 if push.phones(db) else 0
        return 0 if all(r.status == 200 for r in results) else 1
    if a.cmd == "load":
        try:
            print(f"{imports.load(db, a.kind, a.file.read_bytes())} {a.kind} loaded")
        except (OSError, ValueError) as e:
            print(f"Not loaded: {e}", file=sys.stderr)
            return 1
        return 0
    run_id = sweep.run(db, s, trigger="cli", notify_on=not a.no_notify)
    row = db.one("SELECT status, alerts FROM runs WHERE id = ?", run_id)
    if row is None or row["status"] not in ("success", "partial"):
        return 1
    return 1 if row["alerts"].startswith("failed") else 0


if __name__ == "__main__":
    sys.exit(main())
