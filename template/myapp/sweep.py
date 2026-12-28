"""One sweep: read every source, store what it showed, mail what is new and wanted.

The order matters. Listings are marked seen only after the mail that carried them went, so a
failed send leaves them new for the next sweep; a source read for the first time is recorded
at once and announces nothing. A listing the model gave no verdict on is not mailed on the
keyword pass alone: it stays new and is asked about again, and the run says how many it held.
A sweep in which the model answered nothing it was asked is a failed run. A source whose listings
cannot be stored is recorded as failed, and the others go on.

One sweep judges and mails a fixed number of new listings at most, and only so many from one
source. The others stay new for the next sweep; the mail and the run say how many there are.
"""

from __future__ import annotations

import logging
from collections import Counter
from pathlib import Path

from fieldkit import collect, design, images, mail, notify, people, runs, seen
from fieldkit.db import DB
from fieldkit.llm import LLM
from jinja2 import Environment, FileSystemLoader, select_autoescape

from . import judge, sources
from .config import Settings

log = logging.getLogger(__name__)
ENV = Environment(
    loader=FileSystemLoader([Path(__file__).parent / "templates", design.PATH]),
    autoescape=select_autoescape(["html"]),
)
MAX_PHOTOS = 30
MAX_JUDGED = 80  # new listings one sweep judges, over all sources
MAX_PER_SOURCE = 20  # of those, the most from one source, so a busy one leaves room for the rest
MAX_MAILED = 60  # listings one mail carries
HELD = "held"  # the listings the last sweep got no verdict on, which the next one takes last


def store(db: DB, items: list[collect.Item]) -> None:
    stamp = runs.now()
    with db.tx() as c:
        c.executemany(
            "INSERT INTO listings (source, key, name, url, price, image, first_seen, last_seen)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(source, key) DO UPDATE SET name = excluded.name, url = excluded.url,"
            " price = excluded.price, image = excluded.image, last_seen = excluded.last_seen",
            [(i.source, i.key, i.name, i.url, i.price, i.image, stamp, stamp) for i in items],
        )


def _visible(i: collect.Item, prof: dict[str, list[str]], unjudged: set[tuple[str, str]]) -> bool:
    """A listing the keyword pass cannot read stays new, on either pass."""
    try:
        return not judge.hidden(i, prof)
    except Exception as e:  # pylint: disable=broad-exception-caught
        log.warning("held a listing from %s: %s", i.source, type(e).__name__)
        unjudged.add((i.source, i.key))
        return False


def pick(db: DB, s: Settings, new: list[collect.Item]) -> tuple[list[collect.Item], set, set, bool]:
    """What the owner would want of ``new``, the (source, key) of each listing with no verdict,
    the same of each one over a cap, and whether the model gave any verdict (True as well when it
    was asked nothing). With no model set, or nothing in the profile for a model to judge by, the
    keyword pass decides alone; a listing that pass cannot read has no verdict either. One that
    pass hides uses none of a cap."""
    c = s.common
    prof = judge.load(db)
    model = LLM(c.llm_url, c.llm_key, c.llm_model)
    ask = model.on and any(judge.taste(prof).values())
    picks: list[collect.Item] = []
    unjudged: set[tuple[str, str]] = set()
    over: set[tuple[str, str]] = set()
    taken: Counter[str] = Counter()  # by source, what counts towards the caps
    asked = answered = False
    # Last, so listings that never get a verdict cannot use up a cap at every sweep.
    held = {tuple(k) for k in db.get(HELD, [])}
    for i in sorted(new, key=lambda i: (i.source, i.key) in held):
        if not _visible(i, prof, unjudged):  # before any model call
            continue
        if taken[i.source] >= MAX_PER_SOURCE or sum(taken.values()) >= MAX_JUDGED:
            over.add((i.source, i.key))
            continue
        taken[i.source] += 1
        if ask:
            asked = True
            file = images.download(i.image, s.img_dir, referer=i.url)
            got = judge.listing(db, model, prof, i, s.img_dir / file if file else None)
            if got is None:
                unjudged.add((i.source, i.key))
                continue
            answered = True
            if got[0]:
                log.info("dropped a listing from %s: %s", i.source, got[1])
                continue
        picks.append(i)
    over.update((i.source, i.key) for i in picks[MAX_MAILED:])
    return picks[:MAX_MAILED], unjudged, over, answered or not asked


def deliver(
    db: DB,
    s: Settings,
    new: list[collect.Item],
    more: int = 0,
    *,
    unjudged: set[tuple[str, str]] | None = None,
) -> str:
    """Send the mail and the alert; 'sent', 'off', 'failed: <reason>', ``people.NOBODY`` when only
    the alert was wanted, or 'nothing new' when the keyword pass left nothing to send. ``more`` is how many new listings are left for the
    next sweep, which the mail says."""
    c = s.common
    # The keyword pass again, on the profile as it is now: whatever picked these, and however
    # long ago, a keyword added since still keeps a listing out of the mail.
    prof = judge.load(db)
    if unjudged is None:
        unjudged = set()
    new = [i for i in new if _visible(i, prof, unjudged)]
    if not new:
        return "nothing new"
    if not people.ready(c):
        return "off"
    photos = mail.Photos(domain=c.name, limit=MAX_PHOTOS)
    # with nobody to mail, only the alert goes and it needs no photos
    for i in new[:MAX_PHOTOS] if people.addressed(db, c).mail_on else []:
        file = images.download(i.image, s.img_dir, referer=i.url)
        if file:
            photos.add(i.image, mail.thumb(s.img_dir / file))
    count = f"{len(new)} new listing{'s' if len(new) != 1 else ''}"
    subject = f"Myapp: {count}"
    left = f"{more} more new listing{'s' if more != 1 else ''} left for the next sweep."
    html = ENV.get_template("mail.html").render(
        d=design.mail("myapp"),
        new=new,
        src=photos.src,
        link=c.link,
        subject=subject,
        heading=count,
        left=left if more else "",
    )
    lines = [f"{i.name}  {i.price}  {i.url}" for i in new] + (["", left] if more else [])
    text = "\n".join([subject, ""] + lines)
    result = people.NOBODY
    to = people.addressed(db, c)  # whoever opted in, as of now
    if to.mail_on:
        result = mail.send(
            c.smtp_host, c.smtp_port, c.mail_from, to.mail_to, subject, html, text, photos, "Myapp"
        )
        # The mail, in the history; with common=, one that failed says so once.
        notify.keep(db, subject, "", result, link=c.link("/"), common=c)
    if result in ("sent", people.NOBODY):
        first = new[0]
        title, body, button = notify.compose(
            "New listing", first.name, [first.price, first.source], "listing"
        )
        # db= keeps the alert in the history; with common= it also goes to the phone app
        pushed = notify.send(c.apprise_urls, title, body, first.url, button, db=db, common=c)
        log.info("alert: %s", pushed)
        reached = getattr(pushed, "took", False)  # a phone has it, whatever the channels said
        if result == people.NOBODY and pushed.startswith("failed") and not reached:
            return pushed  # it was all there was to send, so the listings stay new
    return result


def run(db: DB, s: Settings, trigger: str = "schedule", notify_on: bool = True) -> int:
    """Run one sweep; returns its run id, or 0 when another sweep is still going."""
    with runs.only(db) as mine:  # sweeps never overlap, across processes too
        return _run(db, s, trigger, notify_on) if mine else 0


def _run(db: DB, s: Settings, trigger: str, notify_on: bool) -> int:
    run_id = runs.start(db, trigger)
    try:
        new: list[collect.Item] = []
        read: dict[str, list[str]] = {}  # the keys each source showed this sweep
        dropped = 0
        outcomes = collect.run(sources.jobs())
        for got in outcomes:
            dropped += got.dropped
            if got.items is None:  # a failed read is not an empty one
                runs.source(db, run_id, got.name, error=got.error, seconds=got.seconds)
                continue
            try:
                store(db, got.items)
                # One row per key, with the same details as the last upsert.
                by_key = {i.key: i for i in got.items}
                fresh = seen.fresh(db, got.name, by_key)
            except Exception as e:  # pylint: disable=broad-exception-caught
                log.warning("source %s failed: %s", got.name, type(e).__name__)
                runs.source(db, run_id, got.name, error=type(e).__name__, seconds=got.seconds)
                continue
            runs.source(db, run_id, got.name, count=len(got.items), seconds=got.seconds)
            new.extend(by_key[k] for k in fresh)
            read[got.name] = [i.key for i in got.items]
        # Take visible listings left over from earlier sweeps in order, before new arrivals.
        pending = {tuple(k): n for n, k in enumerate(db.get("pending", []))}
        for item in new:
            pending.setdefault((item.source, item.key), len(pending))
        new.sort(key=lambda i: pending[i.source, i.key])
        picks, unjudged, over, answered = pick(db, s, new)
        result = "nothing new"
        if picks:
            result = deliver(db, s, picks, len(over), unjudged=unjudged) if notify_on else "off"
        wait = unjudged | over  # left new, for the next sweep
        for name, keys in read.items():
            if result in ("sent", "nothing new", people.NOBODY) or not seen.baselined(db, name):
                seen.commit(db, name, [k for k in keys if (name, k) not in wait])
        # Keep each place through an interrupted read or an unsent mail.
        failed = {got.name for got in outcomes if got.name not in read}
        keep = over.copy()
        if result not in ("sent", "nothing new", people.NOBODY):
            keep.update((i.source, i.key) for i in picks)
        db.put("pending", [k for k in pending if k in keep or k[0] in failed])
        db.put(HELD, sorted(unjudged))
        # Held, left and dropped listings are on the Runs page, and a model that answered
        # nothing fails the run.
        held = f", {len(unjudged)} held: no verdict" if unjudged else ""
        held += f", {len(over)} left for the next sweep" if over else ""
        held += f", {dropped} dropped: malformed" if dropped else ""
        error = "the model gave no verdict" if unjudged and not answered else None
        # With common=, a run that ends as failed says so once; a quiet run says nothing.
        runs.finish(
            db, run_id, alerts=result + held, error=error, common=s.common if notify_on else None
        )
    except Exception as e:  # pylint: disable=broad-exception-caught
        log.exception("sweep crashed")
        if notify_on:
            notify.crashed(db, s.common, e)
        runs.finish(db, run_id, status="failed", error=type(e).__name__)
    return run_id
