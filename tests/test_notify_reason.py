"""notify.send says why a channel refused, in its own words: nothing a channel warned (#24)."""

import http.server
import logging
import secrets
import socketserver
import threading
import urllib.parse

from fieldkit import notify

REFUSED = "failed: a channel refused the message"


NUMBER = "+15557654321"  # as a plugin prints 555-765-4321
SAID = "The 'To' number is not valid"  # the provider's reply, which could echo anything


def _secret() -> str:
    """A credential made for this run, with the delimiters a URL must encode."""
    return f"{secrets.token_hex(4)}&{secrets.token_hex(4)}:{secrets.token_hex(4)}/@{secrets.token_hex(4)}"


def _channel(user: str, password: str, token: str) -> str:
    quote = urllib.parse.quote
    return f"json://{quote(user, safe='')}:{quote(password, safe='')}@host.invalid/?+tok={quote(token, safe='')}"


def _leaky(monkeypatch, gate: threading.Barrier | None = None):
    """A plugin whose refusal warns with its own credentials, as Pushover's does with the user
    key, with one in a form the URL never held, as Twilio's does with a number, and with the
    provider's own reply."""
    from apprise.plugins.custom_json import NotifyJSON

    def send(self, *_args, **_kwargs):
        if gate:
            gate.wait(5)  # both sends are inside Apprise before either warns
        self.logger.warning(
            "Refused for %s:%s (%s) at %s, to %s: %s, error=400.",
            self.user,
            self.password[::-1],
            self.headers.get("tok"),
            self.url(),
            NUMBER,
            SAID,
        )
        return False

    monkeypatch.setattr(NotifyJSON, "send", send)


def test_a_refusal_carries_the_providers_status():
    class Refuse(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # pylint: disable=invalid-name
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            self.send_response(400)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *_args):
            pass

    # Not HTTPServer: its bind looks the host name up, which can take seconds.
    server = socketserver.TCPServer(("127.0.0.1", 0), Refuse)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"json://127.0.0.1:{server.server_address[1]}"
        result = notify.send(url, "t", "b")
        assert result == REFUSED + " (Bad Request, error=400)"
        assert notify.channel_result(url, "t", "b", "", "Open", notify.NORMAL) == "failed"
    finally:
        server.shutdown()
        server.server_close()


def test_a_reason_hides_each_credential_whole_with_encoded_delimiters(monkeypatch):
    _leaky(monkeypatch)
    user, password, token = _secret(), _secret(), _secret()
    result = notify.send(_channel(user, password, token), "t", "b")
    assert result == REFUSED + " (Bad Request, error=400)"  # nothing the plugin wrote
    for value in (user, password, token):
        for piece in [
            value,
            urllib.parse.quote(value, safe=""),
            *value.replace("&", ":").split(":"),
        ]:
            assert piece.strip("/@") not in result


def test_a_handler_already_on_the_apprise_logger_hears_nothing(monkeypatch):
    _leaky(monkeypatch)
    heard: list[str] = []
    handler = logging.Handler(logging.NOTSET)
    handler.emit = lambda record: heard.append(record.getMessage())  # type: ignore[method-assign]
    root = logging.getLogger()
    their = logging.getLogger("apprise")
    their.addHandler(handler)
    root.addHandler(handler)
    try:
        result = notify.send(_channel(_secret(), _secret(), _secret()), "t", "b")
    finally:
        their.removeHandler(handler)
        root.removeHandler(handler)
    assert "error=400" in result and not heard


def test_two_sends_at_once_each_get_only_their_own_reason(monkeypatch):
    gate = threading.Barrier(2)
    _leaky(monkeypatch, gate)
    passwords = [_secret(), _secret()]
    results: dict[int, str] = {}

    def one(i: int) -> None:
        results[i] = notify.send(_channel(_secret(), passwords[i], _secret()), "t", "b")

    threads = [threading.Thread(target=one, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    for i in range(2):
        # Both were inside Apprise together: a capture they shared would give one send both
        # warnings, and the other send's credential unhidden.
        assert results[i].count("error=400") == 1
        for p in passwords:
            assert p not in results[i]


def test_a_reason_is_never_the_channels_own_words(monkeypatch):
    _leaky(monkeypatch)
    url = _channel(_secret(), _secret(), _secret()) + "&to=555-765-4321"
    result = notify.send(url, "t", "b")
    assert result == REFUSED + " (Bad Request, error=400)"
    assert NUMBER not in result and SAID not in result


def test_a_channel_that_cannot_be_reached_says_so():
    with socketserver.TCPServer(("127.0.0.1", 0), http.server.BaseHTTPRequestHandler) as closed:
        port = closed.server_address[1]
    assert notify.send(f"json://127.0.0.1:{port}", "t", "b") == REFUSED + " (connection error)"
