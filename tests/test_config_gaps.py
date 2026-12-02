"""config: a given environment mapping, an explicit data directory or database file."""

import os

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
