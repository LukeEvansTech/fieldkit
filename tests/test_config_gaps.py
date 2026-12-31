"""config: a given environment mapping, an explicit data directory or database file."""

import os
from pathlib import Path

import pytest
from fieldkit import config


def test_a_given_mapping_is_read_in_place_of_the_process_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_MAIL_FROM", "process@example.test")
    monkeypatch.chdir(tmp_path)
    s = config.Common.load(
        "app",
        env={"APP_DATA": str(tmp_path / "d"), "APP_MAIL_FROM": "merged@example.test"},
    )
    assert s.mail_from == "merged@example.test" and s.data_dir == tmp_path / "d"
    assert os.environ["APP_MAIL_FROM"] == "process@example.test"  # untouched
    assert config.Common.load("app", env={}).mail_from == ""  # not the process's value


def test_the_helpers_read_a_given_mapping_too():
    env = {"X_N": "3", "X_F": "1.5", "X_B": "off", "X_S": " v "}
    assert config.env_int("X_N", 0, env) == 3 and config.env_float("X_F", 0, env) == 1.5
    assert config.env_bool("X_B", True, env) is False and config.env_str("X_S", "", env) == "v"


def test_an_explicit_database_file_creates_no_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    s = config.Common.load("app", db_path=tmp_path / "there" / "mine.sqlite3")
    assert s.db_path == tmp_path / "there" / "mine.sqlite3"
    assert s.data_dir == tmp_path / "there"
    assert not (tmp_path / "data").exists() and not (tmp_path / "there").exists()


def test_an_explicit_data_directory_replaces_the_setting_and_is_created(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("APP_DATA", str(tmp_path / "from-env"))
    s = config.Common.load("app", data_dir=tmp_path / "given")
    assert s.db_path == tmp_path / "given" / "app.db" and (tmp_path / "given").is_dir()
    assert not (tmp_path / "from-env").exists()


def test_mkdir_off_creates_nothing_and_the_defaults_are_unchanged(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    config.Common.load("app", mkdir=False)
    assert not (tmp_path / "data").exists()
    s = config.Common.load("app")
    assert (tmp_path / "data").is_dir() and s.db_path.name == "app.db" and s.data_dir.name == "data"


def test_secrets_stay_out_of_repr_with_the_new_options(tmp_path):
    key = "k" + os.urandom(6).hex()
    urls = "u" + os.urandom(6).hex()
    s = config.Common.load(
        "app", env={"APP_LLM_KEY": key, "APPRISE_URLS": urls}, db_path=tmp_path / "a.db"
    )
    assert s.llm_key == key and key not in repr(s) and urls not in repr(s)


def test_a_malformed_mail_port_fails_the_send_and_not_the_load(tmp_path, monkeypatch, caplog):
    from fieldkit import mail

    monkeypatch.setattr(mail.smtplib, "SMTP", lambda *a, **k: 1 / 0)  # never reached
    s = config.Common.load("app", env={"APP_SMTP_PORT": "smtp"}, data_dir=tmp_path)
    assert "APP_SMTP_PORT is not a number" in caplog.text
    for port in (s.smtp_port, 99999):
        result = mail.send(
            "relay.example.test", port, "a@example.test", "b@example.test", "s", "h", "t"
        )
        assert result == "failed: ValueError" and mail.outcome(result) is mail.Outcome.INVALID
    assert (
        config.Common.load("app", env={"APP_SMTP_PORT": "587"}, data_dir=tmp_path).smtp_port == 587
    )


def test_a_mail_port_of_another_type_reaches_the_relay_and_never_raises(monkeypatch):
    from fieldkit import mail

    seen = []

    def relay(_host, port, **_):
        seen.append(port)
        raise OSError

    monkeypatch.setattr(mail.smtplib, "SMTP", relay)
    for port in ("587", None):
        result = mail.send(
            "relay.example.test", port, "a@example.test", "b@example.test", "s", "h", "t"
        )
        assert result == "failed: OSError"
    assert seen == ["587", None]


def test_an_empty_data_directory_given_by_the_app_is_the_current_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    env = {"APP_DATA": ""}
    assert config.Common.load("app", env=env).data_dir.name == "data"  # set but empty: unset
    for given in ("", Path("")):
        s = config.Common.load("app", env=env, data_dir=given)
        assert s.data_dir.resolve() == tmp_path.resolve() and s.db_path == Path("app.db")


def test_the_bind_address_is_loopback_unless_set_and_anything_but_an_ip_address_is_refused():
    for given, address in (({}, "127.0.0.1"), ({"APP_BIND": " "}, "127.0.0.1")):
        assert config.env_bind("APP_BIND", given) == address
    for address in ("192.0.2.10", "::1"):
        assert config.env_bind("APP_BIND", {"APP_BIND": address}) == address
    for wrong in ("localhost", "192.0.2.10:8080", "192.0.2.0/24"):
        with pytest.raises(ValueError, match="APP_BIND is not an IP address"):
            config.env_bind("APP_BIND", {"APP_BIND": wrong})


def test_a_setting_that_is_not_a_number_is_named_and_its_value_is_not_shown():
    for read, wrong, said in (
        (config.env_int, "ninety", "X_N is not a whole number"),
        (config.env_int, "90.0", "X_N is not a whole number"),
        (config.env_float, "ninety", "X_N is not a number"),
    ):
        with pytest.raises(ValueError) as e:
            read("X_N", 1, {"X_N": wrong})
        # no cause either: a traceback would print it, value and all
        assert str(e.value) == said and e.value.__suppress_context__
    with pytest.raises(ValueError, match="^APNS_KEEP_DAYS is not a whole number$"):
        config.Common.load("app", env={"APNS_KEEP_DAYS": "90 days"}, mkdir=False)
