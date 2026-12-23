"""Pages. Sign-in is the cluster's job (the route sits behind Pocket ID); /img is served on a
second, open route so a mail client can load photos without a session."""

from __future__ import annotations

import threading
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.templating import Jinja2Templates

from fieldkit import api, design, guard, metrics, pages, runs, scheduler
from fieldkit.db import DB

from . import sweep
from .config import Settings
from .db import open_db

HERE = Path(__file__).parent
# shortcut: Sleeper's identity is borrowed, use the app's own once it has a row in
# fieldkit's identities.json.
IDENTITY = "sleeper"
TABS = [
    ("listings", "Listings", "/"),
    ("runs", "Runs", "/runs"),
    ("alerts", "Notifications", "/notifications"),
]


def create_app(s: Settings, opened: DB | None = None, start_scheduler: bool = False) -> FastAPI:
    db = opened or open_db(s.common.db_path)
    app = FastAPI(title="myapp", docs_url=None, redoc_url=None)
    tpl = Jinja2Templates(directory=HERE / "templates")
    c = s.common
    design.mount(app)
    pages.register(tpl.env, IDENTITY, TABS, tz=c.timezone)
    chrome = {"version": c.version, "sign_out_url": c.sign_out_url}  # what the base page reads
    guard.warn_if_open(s.hosts)
    app.add_middleware(guard.HostGuard, hosts=s.hosts)

    @app.get("/", response_class=HTMLResponse)
    def home(request: Request, q: str = ""):
        q = q.strip()
        # searched before the limit, so an older listing is still found
        listings = db.all(
            "SELECT * FROM listings WHERE found(?, name, source)"
            " ORDER BY first_seen DESC, name LIMIT 200",
            q,
        )
        return tpl.TemplateResponse(
            request,
            "home.html",
            {**chrome, "listings": listings, "q": q, "nav": "listings"},
        )

    pages.errors(app, tpl, version=c.version)
    pages.runs_page(
        app,
        tpl,
        db=db,
        schedule=s.schedule,
        tz=c.timezone,
        columns=[("Mail", "alerts")],
        context=lambda request: {**chrome, "nav": "runs"},
    )
    pages.run_now(
        app, start=lambda trigger: runs.begin(db, lambda t: bool(sweep.run(db, s, t)), trigger)
    )
    pages.notifications_page(
        app,
        tpl,
        db=db,
        context=lambda request: {**chrome, "nav": "alerts"},
    )

    @app.get("/img/{name}")
    def img(name: str):
        path = s.img_dir / name
        if "/" in name or ".." in name or not path.is_file():
            raise HTTPException(404)
        return FileResponse(path, media_type="image/jpeg")

    # The alert reads this gauge: a sweep counts only when it read listings and its mail did
    # not fail.
    delivered = runs.DELIVERED + " AND alerts NOT LIKE 'failed%'"
    metrics.mount(
        app,
        "myapp",
        s.common.version,
        lambda: runs.last_success(db, delivered),
        lambda: {"listings": db.all("SELECT COUNT(*) n FROM listings")[0]["n"]},
        db=db,  # with the schedule: the fieldkit_* metrics every app shares
        schedule=s.schedule,
        tz=c.timezone,
    )
    # The phone app's status and runs. Mount it after any error handler the app adds, so its
    # own pages keep their error answers.
    api.mount(
        app,
        name="myapp",
        version=s.common.version,
        db=db,
        next_run=lambda: scheduler.next_time(s.schedule, s.common.timezone),
        common=s.common,  # a crash the phone app reports is told
    )

    if start_scheduler:
        scheduler.start(s.schedule, s.common.timezone, lambda: sweep.run(db, s), "sweep")
        if scheduler.missed(s.schedule, s.common.timezone, runs.last_started(db)):
            # A fresh volume, or a restart that cost the last scheduled sweep: run it now, not
            # at the next scheduled time, so one badly timed deploy does not lose a day.
            threading.Thread(target=sweep.run, args=(db, s, "start"), daemon=True).start()
    return app
