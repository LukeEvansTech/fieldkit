"""Pages. Sign-in is the cluster's job (the route sits behind Pocket ID); /img is served on a
second, open route so a mail client can load photos without a session."""

from __future__ import annotations

import threading
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from fieldkit import api, collect, design, guard, metrics, pages, people, runs, scheduler
from fieldkit.db import DB
from starlette.datastructures import UploadFile

from . import imports, sweep
from .config import Settings
from .db import open_db

HERE = Path(__file__).parent
IDENTITY = "myapp"  # its row in fieldkit's identities.json
MAX_UPLOAD = 5_000_000
FORM_OVERHEAD = 4096  # the multipart boundaries and the kind field around the file
TABS = [
    ("listings", "Listings", "/"),
    ("runs", "Runs", "/runs"),
    ("alerts", "Notifications", "/notifications"),
    ("settings", "Settings", "/settings"),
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
        # Search and sort the displayed text. Offer a link only when the bounded
        # text matches the entire stored address, including its byte length.
        listings = db.all(
            "SELECT name, price, source, CASE WHEN url = substr(url, 1, ?) THEN url END AS url"
            " FROM (SELECT substr(name, 1, ?) AS name, substr(price, 1, ?) AS price,"
            " substr(source, 1, ?) AS source, url, first_seen FROM listings)"
            " WHERE found(?, name, source) ORDER BY first_seen DESC, name LIMIT 200",
            collect.MAX_LINK,
            collect.MAX_NAME,
            collect.MAX_PRICE,
            collect.MAX_NAME,
            q,
        )
        return tpl.TemplateResponse(
            request,
            "home.html",
            {**chrome, "listings": listings, "q": q, "nav": "listings"},
        )

    pages.errors(app, tpl, version=c.version, forms={"/import": ("Back to Runs", "/runs")})
    pages.runs_page(
        app,
        tpl,
        db=db,
        schedule=s.schedule,
        tz=c.timezone,
        columns=[("Mail", "alerts")],
        template="runs.html",  # the shared page, and the form that loads the owner's data
        context=lambda request: {
            **chrome,
            "nav": "runs",
            "owned": db.all("SELECT COUNT(*) n FROM owned")[0]["n"],
        },
    )

    def job(trigger: str) -> bool:
        return bool(sweep.run(db, s, trigger))  # False when another sweep holds the lock

    pages.run_now(app, start=lambda trigger: runs.begin(db, job, trigger))
    pages.notifications_page(
        app,
        tpl,
        db=db,
        context=lambda request: {**chrome, "nav": "alerts"},
    )
    # Settings: each person's own newsletter toggle, once the gateway says who is signed in
    people.mount(app, tpl, db=db, common=c, context=lambda request: {**chrome, "nav": "settings"})

    # The owner's own data comes in here, never through the repository. No login in the app, so
    # no CSRF cookie: a write another site made the browser send is refused.
    @app.post("/import", dependencies=[Depends(guard.same_origin)])
    async def import_data(request: Request):
        # Refused on the declared length: the form parser writes a file part of any size to disk.
        length = request.headers.get("content-length", "")
        if not length.isdigit():
            raise HTTPException(411, "length required")
        if int(length) > MAX_UPLOAD + FORM_OVERHEAD:
            raise HTTPException(413, "file too large")
        async with request.form() as form:
            kind, file = form.get("kind"), form.get("file")
            if not isinstance(kind, str) or not isinstance(file, UploadFile):
                raise HTTPException(400, "no kind or no file")
            raw = await file.read(MAX_UPLOAD + 1)
        if len(raw) > MAX_UPLOAD:
            raise HTTPException(413, "file too large")
        try:
            imports.load(db, kind, raw)
        except ValueError as e:  # the type only: the reason can quote the file
            raise HTTPException(400, f"not loaded: {type(e).__name__}") from e
        return RedirectResponse("/runs", status_code=303)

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
        # Waits for a sweep someone started by hand, instead of losing the scheduled one.
        scheduler.start(s.schedule, c.timezone, lambda: runs.scheduled(db, c, s.schedule, job))
        if scheduler.missed(s.schedule, s.common.timezone, runs.last_started(db)):
            # A fresh volume, or a restart that cost the last scheduled sweep: run it now, not
            # at the next scheduled time, so one badly timed deploy does not lose a day.
            threading.Thread(target=sweep.run, args=(db, s, "start"), daemon=True).start()
    return app
