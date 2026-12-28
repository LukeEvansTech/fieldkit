"""Everybody gets their own email, read as it arrives at a relay."""

import email
import functools
import smtplib
import socketserver
import threading

import pytest
from fieldkit import mail
from fieldkit.mail import Outcome

A, B, C = "a@x.test", "b@x.test", "c@x.test"


class _Session(socketserver.StreamRequestHandler):
    def say(self, line):
        self.wfile.write(line.encode() + b"\r\n")

    def handle(self):
        relay, to = self.server, []
        relay.connections += 1
        self.say("220 hi")
        while line := self.rfile.readline().decode():
            verb = line[:4].upper().strip()
            if verb == "MAIL" and to:  # the last mail was never reset
                self.say("503 nested MAIL")
                continue
            if verb == "RCPT":
                to.append(line.partition("<")[2].partition(">")[0])
                answer = relay.answers.get(to[-1], "250 ok")
                self.say(answer)
                if answer.startswith("421"):
                    return
            elif verb == "DATA" and to[0] in relay.before:
                self.say(relay.before[to[0]])
            elif verb == "DATA":
                self.say("354 go")
                data = b""
                while not data.endswith(b"\r\n.\r\n"):
                    data += self.rfile.readline()
                answer = relay.after.get(to[0], "250 ok")
                if not answer:
                    return  # hung up without a reply
                if answer.startswith("250"):
                    relay.got.append((to, data))
                self.say(answer)
                to = []
            elif verb == "RSET":
                to = []
                self.say("250 ok")
            elif verb == "QUIT":
                self.say("221 bye")
                return
            else:
                self.say("250 ok")


@pytest.fixture
def relay():
    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), _Session) as server:
        server.daemon_threads = True
        server.got, server.connections = [], 0
        server.answers, server.before, server.after = {}, {}, {}
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield server
        server.shutdown()


@pytest.fixture(autouse=True)
def _own_name(monkeypatch):
    named = functools.partial(smtplib.SMTP, local_hostname="localhost")  # else it looks it up
    monkeypatch.setattr(mail.smtplib, "SMTP", named)


def send(relay, to, photos=None):
    html = f'<p>h</p><img src="{photos.src("p")}">' if photos else "<p>h</p>"
    return mail.send(*relay.server_address, "app@x.test", to, "3 new", html, "t", photos, "App")


def test_each_person_gets_their_own_mail_and_nobody_elses_address(relay):
    photos = mail.Photos()
    photos.add("p", b"a photo")
    assert send(relay, f"Ann <{A}>, {B}, {A}", photos) == "sent"
    assert [to for to, _ in relay.got] == [[A], [B]] and relay.connections == 1
    first, second = (email.message_from_bytes(data) for _, data in relay.got)
    assert first["To"] == f"Ann <{A}>" and second["To"] == B
    assert B.encode() not in relay.got[0][1] and A.encode() not in relay.got[1][1]
    assert first["Message-ID"] != second["Message-ID"]
    for msg in (first, second):
        assert msg.get_all("To") == [msg["To"]] and len(msg.get_all("Message-ID")) == 1
        assert msg["Subject"] == "3 new" and msg["From"] == "App <app@x.test>"
        pictures = [p for p in msg.walk() if p.get_content_type() == "image/jpeg"]
        assert [p.get_payload(decode=True) for p in pictures] == [b"a photo"]


def test_one_person_listed_twice_gets_one_mail(relay):
    assert send(relay, f"Ann <{A}>, {A}, A@X.test") == "sent"
    assert [to for to, _ in relay.got] == [[A]]


def test_one_address_is_sent_as_it_was_given(relay):
    assert send(relay, f"Ann <{A}>") == "sent"
    ((to, data),) = relay.got
    assert to == [A] and email.message_from_bytes(data)["To"] == f"Ann <{A}>"


@pytest.mark.parametrize("where", ["answers", "before", "after"])
def test_a_refusal_stops_only_that_persons_mail(relay, where):
    getattr(relay, where)[A] = "550 no"
    result = send(relay, f"{A}, {B}, {C}")
    assert [to for to, _ in relay.got] == [[B], [C]]
    assert result == "failed: 1 recipient(s) refused"
    assert mail.outcome(result) is Outcome.PARTIAL  # never sent again by itself: two have it


def test_everybody_refused_may_be_tried_again(relay):
    relay.answers.update({A: "550 no", B: "451 later"})
    result = send(relay, f"{A}, {B}")
    assert result == "failed: SMTPRecipientsRefused" and not relay.got
    assert mail.outcome(result) is Outcome.REJECTED


def test_a_relay_that_hangs_up_leaves_the_rest_unsent(relay):
    relay.answers[A] = "421 busy"
    assert mail.outcome(send(relay, f"{A}, {B}")) is Outcome.REJECTED and not relay.got
    relay.answers = {B: "421 busy"}
    assert send(relay, f"{A}, {B}, {C}") == "failed: 2 recipient(s) refused"
    assert [to for to, _ in relay.got] == [[A]]


def test_a_mail_without_a_reply_is_not_sent_again_by_itself(relay):
    relay.after[B] = ""
    assert mail.outcome(send(relay, f"{A}, {B}")) is Outcome.UNCONFIRMED
