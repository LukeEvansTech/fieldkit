"""Pages. Sign-in is the cluster's job (the route sits behind Pocket ID); /img is served on a
second, open route so a mail client can load photos without a session."""

from __future__ import annotations

import threading
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from fieldkit import api, config, design, guard, metrics, runs, scheduler
from fieldkit.db import DB

from . import sweep
from .config import Settings
from .db import open_db

HERE = Path(__file__).parent


def create_app(s: Settings, opened: DB | None = None, start_scheduler: bool = False) -> FastAPI:
    db = opened or open_db(s.common.db_path)
    app = FastAPI(title="myapp", docs_url=None, redoc_url=None)
    tpl = Jinja2Templates(directory=HERE / "templates")
    design.mount(app)
    guard.warn_if_open(s.hosts)
    app.add_middleware(guard.HostGuard, hosts=s.hosts)

    @app.get("/", response_class=HTMLResponse)
    def home(request: Request):
        listings = db.all("SELECT * FROM listings ORDER BY first_seen DESC, name LIMIT 200")
        last = db.one("SELECT * FROM runs ORDER BY id DESC LIMIT 1")
        return tpl.TemplateResponse(
            request,
            "home.html",
            {
                "listings": listings,
                "last": last,
                "coverage": runs.coverage(db, last["id"]) if last else [],
                "next_at": scheduler.next_time(s.schedule, s.common.timezone),
                "version": s.common.version,
                # shortcut: read here while requirements.in pins a fieldkit whose Common lacks
                # the field; use s.common.sign_out_url once the pin is past v0.7.0
                "sign_out_url": config.env_str("MYAPP_SIGN_OUT_URL"),
            },
        )

    @app.post("/sweep", dependencies=[Depends(guard.same_origin)])
    def sweep_now():
        threading.Thread(target=sweep.run, args=(db, s, "manual"), daemon=True).start()
        return RedirectResponse("/", status_code=303)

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
    )

    # What a phone app reads. No sign-in here either: the gateway checks the phone's token on
    # this same route, so /api/v1 must never be on the open one.
    # shortcut: needs a fieldkit tag that has fieldkit.api; move the pin in requirements.in past
    # v0.10.1 before copying this template
    api.mount(
        app,
        name="myapp",
        version=s.common.version,
        db=db,
        next_run=lambda: scheduler.next_time(s.schedule, s.common.timezone),
        delivered=delivered,
    )

    if start_scheduler:
        scheduler.start(s.schedule, s.common.timezone, lambda: sweep.run(db, s), "sweep")
        if scheduler.missed(s.schedule, s.common.timezone, runs.last_started(db)):
            # A fresh volume, or a restart that cost the last scheduled sweep: run it now, not
            # at the next scheduled time, so one badly timed deploy does not lose a day.
            threading.Thread(target=sweep.run, args=(db, s, "start"), daemon=True).start()
    return app
