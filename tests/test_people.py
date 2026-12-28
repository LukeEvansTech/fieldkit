"""Who gets the app's email: the address each person signs in with, and their own switch."""

import json
import re
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.templating import Jinja2Templates
from fastapi.testclient import TestClient
from fieldkit import api, guard, pages, people, views
from fieldkit.config import Common
from fieldkit.db import DB

FIXTURE = Path(__file__).parent / "fixtures" / "phone" / "email.json"
SAM, KIT = "sam@example.test", "Kit@example.test"
MAIL = {"T_SMTP_HOST": "relay.example", "T_MAIL_FROM": "app@example.test"}
MAIL |= {"T_PUBLIC_URL": "https://app.example.test", "T_MAIL_TO": SAM}


def as_(account, address=None):
    said = {people.ACCOUNT: account}
    return said | ({people.EMAIL: address} if address is not None else {})


def build(tmp_path, env=None, hosts=None, accepts=None, **options):
    def let_in(request: Request):
        if accepts and request.headers.get(people.ACCOUNT) not in accepts:
            raise HTTPException(403, "Not added.")

    db = DB(tmp_path / "app.db")
    common = Common.load("T", env=MAIL | (env or {}), data_dir=tmp_path)
    app = FastAPI(dependencies=[Depends(let_in)])
    tpl = Jinja2Templates(directory=str(tmp_path))
    pages.register(tpl.env, "okimono", [("alerts", "Notifications", "/notifications")])
    pages.notifications_page(app, tpl, db=db)
    if listed := options.pop("pages", None):
        views.mount(app, tpl, db=db, pages=listed)
    people.mount(app, None if listed else tpl, db=lambda: db, common=common, **options)
    api.mount(app, name="okimono", version="1", db=db, ledger=False)
    app.add_middleware(guard.HostGuard, hosts=hosts)

    @app.get("/health")
    def _health():
        return "ok"

    return TestClient(app, follow_redirects=False), db, common


def to(db, common, **options):
    return people.addressed(db, common, **options).mail_to


def test_the_setting_is_used_until_its_owner_signs_in_and_then_their_switch_decides(tmp_path):
    client, db, common = build(tmp_path)
    assert to(db, common) == SAM  # nobody has visited
    client.get("/notifications", headers=as_("kit", KIT))
    assert to(db, common) == SAM  # a new person starts off
    client.get("/notifications", headers=as_("sam", SAM.upper()))
    assert to(db, common) == SAM.upper()  # the setting's owner starts on, with one copy
    off = client.put("/api/v1/email", json={"on": False}, headers=as_("sam", SAM))
    assert off.json()["on"] is False
    assert to(db, common) == "" and not people.addressed(db, common).mail_on
    client.put("/api/v1/email", json={"on": True}, headers=as_("kit", KIT))
    assert to(db, common) == KIT
    client.get("/notifications", headers=as_("sam", SAM))
    assert to(db, common) == KIT  # another visit does not switch it back on


def test_a_setting_somebody_signed_in_with_is_never_mailed_by_itself_again(tmp_path):
    client, db, common = build(tmp_path)
    sam = as_("sam", SAM)
    client.put("/api/v1/email", json={"on": False}, headers=sam)
    client.get("/notifications", headers=as_("sam", "moved@example.test"))
    assert to(db, common) == ""  # they switched it off, whatever address they have now
    assert people.forget(db, "sam") and to(db, common) == ""
    client.get("/notifications", headers=sam)  # let back in, in the same process
    assert to(db, common) == SAM


def test_a_setting_with_a_name_in_it_is_the_same_person(tmp_path):
    client, db, common = build(tmp_path, env={"T_MAIL_TO": f'"Green, Sam" <{SAM}>, kit@x.test'})
    assert to(db, common) == f"{SAM}, kit@x.test"
    odd = Common.load("T", env=MAIL | {"T_MAIL_TO": f'Sam (Green, S) <"sam"@example.test>, {KIT}'})
    assert to(db, odd) == f"{SAM}, {KIT}"
    odd = Common.load("T", env=MAIL | {"T_MAIL_TO": f"{SAM},\n{KIT}"})
    assert to(db, odd) == f"{SAM}, {KIT}"
    client.get("/notifications", headers=as_("sam", SAM))
    client.put("/api/v1/email", json={"on": False}, headers=as_("sam", SAM))
    assert to(db, common) == "kit@x.test"


def test_a_header_on_a_path_that_opens_without_signing_in_is_not_believed(tmp_path):
    client, db, common = build(tmp_path, public=("/api/v1/status/", "/other"))
    client.get("/notifications", headers=as_("sam", SAM))
    client.get("/api/v1/status", headers=as_("sam", "eve@example.test"))
    assert to(db, common) == SAM
    client.get("/api/v1/runs", headers=as_("sam", "new@example.test"))
    assert to(db, common) == "new@example.test"

    @client.app.get("/other/card")
    def _card(request: Request):  # it asks who is reading, with nobody signed in
        return people.state(request)

    assert client.get("/other/card", headers=as_("sam", "eve@example.test")).json() is None
    outer = FastAPI()
    outer.mount("/reader", client.app)
    inside = TestClient(outer)
    inside.get("/reader/other/card", headers=as_("sam", "eve@example.test"))
    assert to(db, common) == "new@example.test"


def test_an_app_can_start_everybody_on_and_keep_out_accounts_it_refuses(tmp_path):
    allow = {"sam", "kit"}.__contains__
    client, db, common = build(tmp_path, default=True, allow=allow, accepts={"sam", "kit"})
    for account, address in (("kit", KIT), ("sam", SAM), ("eve", "eve@example.test")):
        client.get("/notifications", headers=as_(account, address))
    assert to(db, common, allow=allow) == f"{KIT}, {SAM}"
    assert to(db, common, allow={"kit"}.__contains__) == KIT  # access ended: not by the setting
    assert client.get("/api/v1/email", headers=as_("eve", "eve@x.test")).status_code == 403
    assert people.forget(db, "kit") and not people.forget(db, "kit")
    assert to(db, common, allow=allow) == SAM


def test_a_new_address_replaces_the_old_one_and_keeps_the_choice(tmp_path):
    client, db, common = build(tmp_path)
    client.put("/api/v1/email", json={"on": True}, headers=as_("kit", KIT))
    client.get("/api/v1/status", headers=as_("kit", "new@example.test"))
    client.get("/api/v1/status", headers=as_("kit"))  # a token with no address changes nothing
    assert client.get("/api/v1/email", headers=as_("kit")).json()["available"] is False
    assert client.put("/api/v1/email", json={"on": False}, headers=as_("kit")).status_code == 422
    assert to(db, common) == f"new@example.test, {SAM}"


def test_two_accounts_with_one_address_share_the_switch(tmp_path):
    client, db, common = build(tmp_path)
    client.get("/notifications", headers=as_("sam", SAM))
    client.put("/api/v1/email", json={"on": False}, headers=as_("sam", SAM))
    client.get("/notifications", headers=as_("sam-too", SAM))
    assert to(db, common) == ""
    client.put("/api/v1/email", json={"on": True}, headers=as_("sam-too", SAM))
    assert to(db, common) == SAM
    assert client.get("/api/v1/email", headers=as_("sam", SAM)).json()["on"] is True


def test_an_empty_list_of_accounts_lets_nobody_in(tmp_path):
    class Listed(set):
        __call__ = set.__contains__

    client, db, common = build(tmp_path, allow=Listed(), default=True)
    client.get("/notifications", headers=as_("kit", KIT))
    people.remember(db, "old", "old@x.test", on=True)
    assert to(db, common, allow=Listed()) == SAM


def test_moving_to_an_address_somebody_switched_off_takes_their_choice(tmp_path):
    client, db, common = build(tmp_path)
    client.put("/api/v1/email", json={"on": False}, headers=as_("sam", SAM))
    client.put("/api/v1/email", json={"on": True}, headers=as_("kit", KIT))
    client.get("/notifications", headers=as_("kit", SAM))
    assert to(db, common) == ""
    assert client.get("/api/v1/email", headers=as_("kit", SAM)).json()["on"] is False


def test_an_account_the_app_refuses_now_cannot_change_a_kept_choice(tmp_path):
    allowed = {"sam", "sam-too"}
    client, db, common = build(tmp_path, allow=allowed.__contains__)
    for account in ("sam", "sam-too"):
        client.get("/notifications", headers=as_(account, SAM))
    allowed.remove("sam-too")
    gone = as_("sam-too", SAM)
    assert client.get("/api/v1/email", headers=gone).json()["available"] is False
    assert client.put("/api/v1/email", json={"on": False}, headers=gone).status_code == 422
    assert to(db, common, allow=allowed.__contains__) == SAM


def test_it_says_what_is_wrong_in_an_app_with_no_other_phone_routes(tmp_path):
    app = FastAPI()
    common = Common.load("T", env=MAIL, data_dir=tmp_path)
    people.mount(app, db=DB(tmp_path / "app.db"), common=common)
    answer = TestClient(app).put("/api/v1/email", json={"on": True})
    assert answer.status_code == 422 and "newsletter" in answer.json()["error"]


@pytest.mark.parametrize(
    "address",
    ["", "sam", "sam@", "a@example.test, b@example.test", "Sam <sam@example.test>", "a b@x.test"]
    + ["a@example..test", "=?utf-8?q?sam?=@example.test", "a@.test", "a@example.test."]
    + ["é@example.test".encode().decode("latin-1"), "a" * 250 + "@x.test", "a;b@example.test"]
    + [".sam@example.test", "a..b@example.test", "=?utf-8?q?a=0Ab?=@example.test"],
)
def test_text_that_is_not_one_plain_address_is_never_kept(tmp_path, address):
    client, db, common = build(tmp_path, default=True)
    said = {people.ACCOUNT: b"kit", people.EMAIL: address.encode("latin-1")}
    assert client.get("/notifications", headers=said).status_code == 200
    assert to(db, common) == SAM
    assert people.remember(db, "kit", address + "\r\nBcc: x@example.test", on=True) is None


def test_a_refused_request_a_probe_and_an_unknown_host_record_nobody(tmp_path):
    client, db, common = build(
        tmp_path, default=True, accepts={"sam"}, hosts=frozenset({"testserver"})
    )
    assert client.get("/notifications", headers=as_("eve", "eve@x.test")).status_code == 403
    client.get("/health", headers=as_("sam", "eve@x.test"))
    bad = as_("sam", "eve@x.test") | {"host": "elsewhere.example"}
    assert client.get("/notifications", headers=bad).status_code == 400
    assert to(db, common) == SAM and not people.switch(db, "sam", True)


def test_a_redirect_before_the_app_refused_somebody_records_nobody(tmp_path):
    client, db, common = build(tmp_path, default=True, accepts={"sam"})
    said = as_("eve", "eve@x.test")
    assert client.get("/notifications/", headers=said).status_code == 307
    assert client.get("/notifications", headers=said).status_code == 403
    assert to(db, common) == SAM


def test_a_slow_request_does_not_put_an_old_address_back(tmp_path):
    _, db, common = build(tmp_path)
    people.remember(db, "kit", "old@example.test", on=True, at=1)
    people.remember(db, "kit", "new@example.test", on=True, at=3)
    assert (
        people.remember(db, "kit", "old@example.test", on=True, at=2).address == "new@example.test"
    )
    assert "old@example.test" not in to(db, common)
    held = people._People(db, common, True, None, ())  # pylint: disable=protected-access
    held.note("kit", "new@example.test", 9)  # said again, so anything before it is older
    held.note("kit", "old@example.test", 8)
    assert "old@example.test" not in to(db, common)
    held.note("kit", "newer@example.test", 10)
    assert "newer@example.test" in to(db, common)


def test_a_quoted_name_in_the_setting_keeps_its_spaces(tmp_path):
    _, db, common = build(tmp_path)
    held = replace(common, mail_to='"a  b"@example.test,\n"a b"@example.test')
    assert to(db, held) == '"a  b"@example.test, "a b"@example.test'


def test_a_database_that_fails_never_costs_the_page(tmp_path, monkeypatch):
    client, _, _ = build(tmp_path)

    def broken(*_args, **_options):
        raise OSError("disk")

    monkeypatch.setattr(people, "remember", broken)
    assert client.get("/api/v1/status", headers=as_("sam", SAM)).status_code == 200


def test_the_phone_reads_and_sets_the_switch(tmp_path):
    client, _, _ = build(tmp_path)
    recorded = json.loads(FIXTURE.read_text(encoding="utf-8"))
    sam = as_("sam", SAM)
    assert client.get("/api/v1/email", headers=sam).json() == recorded["on"]
    assert client.put("/api/v1/email", json={"on": False}, headers=sam).json() == recorded["off"]
    assert client.get("/api/v1/email").json() == recorded["unavailable"]
    for body, code in (({}, 400), ({"on": 1}, 400), ({"on": "true"}, 400), ([], 422)):
        assert client.put("/api/v1/email", json=body, headers=sam).status_code == code
    for body, code in (("", 400), ("no", 400), (json.dumps({"on": True, "x": "x" * 5000}), 413)):
        assert client.put("/api/v1/email", content=body, headers=sam).status_code == code
    assert client.get("/api/v1/email", headers=sam).json()["on"] is False
    assert client.put("/api/v1/email", json={"on": True}).status_code == 422
    program = as_("client-agent")  # a program's token has no address
    assert client.get("/api/v1/email", headers=program).json() == recorded["unavailable"]
    cross = sam | {"origin": "https://elsewhere.example", "sec-fetch-site": "cross-site"}
    assert client.put("/api/v1/email", json={"on": True}, headers=cross).status_code == 403


@pytest.mark.parametrize("listed", [None, [("wants", "Wants", "cards")]])
def test_the_settings_page_has_the_toggle_for_a_person_only(tmp_path, listed):
    client, db, common = build(tmp_path, pages=listed)
    nobody = client.get("/settings").text
    assert people.LABEL not in nobody and ("Nothing to set here" in nobody) is (listed is None)
    assert ("How each page opens" in nobody) is bool(listed)
    kit = as_("kit", KIT) | {"content-type": "application/x-www-form-urlencoded"}
    page = client.get("/settings", headers=kit).text
    assert "You get no emails from this app." in page and "Nothing to set here" not in page
    assert re.search(r'action="/settings/newsletter"[^>]* data-send>', page)
    assert re.search(r'type="checkbox" name="on"\s+value="1" aria', page)
    pressed = client.post("/settings/newsletter", content="on=1", headers=kit)
    assert pressed.status_code == 303 and pressed.headers["location"] == "/settings?saved=1"
    page = client.get("/settings?saved=1", headers=kit).text
    assert f"Sent to {KIT}." in page and "Saved." in page
    assert re.search(r'type="checkbox" name="on"\s+value="1" checked', page)
    assert to(db, common) == f"{KIT}, {SAM}"
    client.post("/settings/newsletter", content="", headers=kit)  # an unticked box sends nothing
    assert to(db, common) == SAM
    cross = kit | {"origin": "https://elsewhere.example"}
    assert client.post("/settings/newsletter", content="on=1", headers=cross).status_code == 403
    form = {"content-type": kit["content-type"]}
    assert client.post("/settings/newsletter", content="on=1", headers=form).status_code == 422
    big = client.post("/settings/newsletter", content="on=" + "1" * 5000, headers=kit)
    assert big.status_code == 413 and to(db, common) == SAM


def test_there_is_no_switch_when_the_app_cannot_send_mail(tmp_path):
    client, _, _ = build(tmp_path, env={"T_SMTP_HOST": ""})
    sam = as_("sam", SAM)
    assert client.get("/api/v1/email", headers=sam).json()["available"] is False
    assert people.LABEL not in client.get("/settings", headers=sam).text


def test_mail_can_be_addressed_with_no_setting_and_from_a_read_only_database(tmp_path):
    client, db, common = build(tmp_path, env={"T_MAIL_TO": ""})
    reader = DB(tmp_path / "app.db", read_only=True)
    assert to(reader, common) == "" == to(db, common)
    assert not people.switch(db, "kit", True) and not people.forget(db, "kit")
    assert not db.all("SELECT 1 FROM sqlite_master WHERE name LIKE 'fk_people%'")  # only read
    client.put("/api/v1/email", json={"on": True}, headers=as_("kit", KIT))
    assert to(reader, common) == to(db, common) == KIT
    assert people.addressed(reader, common).mail_on and not common.mail_on
