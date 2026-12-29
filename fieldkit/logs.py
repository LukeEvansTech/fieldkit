"""One log format for every app: a JSON object a line, which the cluster's collector turns into
fields (``level``, ``logger``, ``message``, ``traceback``), so one rule finds every app's errors.

    logs.setup()  # first thing in main()
    uvicorn.run(app, host=..., port=..., log_config=None)  # or uvicorn's own set-up undoes it

A traceback is one record, not a line each. The access log keeps its lines but for a probe that
was answered, and never shows a query string (a signed link carries its proof there) or a phone's
push token.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import re
from urllib.parse import unquote

from . import traces

# the rest of the path is the phone's push token
_DEVICE = re.compile(r"(/devices/).+", re.I | re.S)


class _Json(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        at = dt.datetime.fromtimestamp(record.created, dt.timezone.utc)
        out = {
            "time": at.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            **traces.log_fields(record.exc_info[1] if record.exc_info else None),
        }
        if record.exc_info:
            out["traceback"] = self.formatException(record.exc_info)
        return json.dumps(out, ensure_ascii=False)


def probe(path: str, status: int) -> bool:
    """Whether a request is a health check or a scrape that was answered."""
    return status < 400 and (path == "/metrics" or path.endswith("/health"))


def _access(record: logging.LogRecord) -> bool:
    """uvicorn's access record: address, method, path with its query, HTTP version, status."""
    args = record.args
    if not isinstance(args, tuple) or len(args) != 5:
        return True
    path, status = unquote(str(args[2]).partition("?")[0]), args[4]  # read as the router reads it
    path = _DEVICE.sub(r"\1...", path)
    record.args = (*args[:2], path, *args[3:])
    return not (isinstance(status, int) and probe(path, status))


def setup() -> None:
    """Send every logger, uvicorn's too, to stderr as JSON from INFO up. A second call changes
    nothing."""
    handler = logging.StreamHandler()
    handler.setFormatter(_Json())
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):  # an app started by uvicorn itself
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True
    access = logging.getLogger("uvicorn.access")
    access.setLevel(logging.INFO)
    if _access not in access.filters:
        access.addFilter(_access)
