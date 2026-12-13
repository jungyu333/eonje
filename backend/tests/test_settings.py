import traceback

import pytest
from pydantic import ValidationError

from config.settings import Env, database_config


@pytest.fixture(autouse=True)
def _clear_django_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "DJANGO_DEBUG",
        "DJANGO_SECRET_KEY",
        "DJANGO_ALLOWED_HOSTS",
        "DJANGO_DATABASE_URL",
        "EONJE_DATABASE_URL",
    ):
        monkeypatch.delenv(name, raising=False)


def test_missing_secret_key_with_debug_off_is_rejected() -> None:
    # GIVEN no secret key and debug off (the default)
    # WHEN the settings are built
    # THEN validation fails
    with pytest.raises(ValidationError):
        Env(_env_file=None)


def test_whitespace_secret_key_with_debug_off_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # GIVEN a secret key of whitespace only and debug off
    monkeypatch.setenv("DJANGO_SECRET_KEY", "   ")

    # WHEN the settings are built
    # THEN validation fails
    with pytest.raises(ValidationError):
        Env(_env_file=None)


def test_missing_secret_key_with_debug_on_uses_a_development_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # GIVEN no secret key and debug on
    monkeypatch.setenv("DJANGO_DEBUG", "1")

    # WHEN the settings are built
    env = Env(_env_file=None)

    # THEN a non-empty development key is used
    assert env.secret_key.get_secret_value().strip() != ""


@pytest.mark.parametrize("debug", ["0", "1"])
def test_given_secret_key_is_used_whether_debug_is_on_or_off(
    monkeypatch: pytest.MonkeyPatch, debug: str
) -> None:
    # GIVEN a secret key and debug set either way
    monkeypatch.setenv("DJANGO_SECRET_KEY", "given-key")
    monkeypatch.setenv("DJANGO_DEBUG", debug)

    # WHEN the settings are built
    env = Env(_env_file=None)

    # THEN the given key is kept as is
    assert env.secret_key.get_secret_value() == "given-key"


def test_secret_key_does_not_appear_in_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    # GIVEN a secret key
    monkeypatch.setenv("DJANGO_SECRET_KEY", "very-secret-value")

    # WHEN the settings are built and rendered with repr
    text = repr(Env(_env_file=None))

    # THEN the key value is not shown
    assert "very-secret-value" not in text


def test_empty_debug_means_off(monkeypatch: pytest.MonkeyPatch) -> None:
    # GIVEN DJANGO_DEBUG set to an empty string and a secret key
    monkeypatch.setenv("DJANGO_DEBUG", "")
    monkeypatch.setenv("DJANGO_SECRET_KEY", "given-key")

    # WHEN the settings are built
    env = Env(_env_file=None)

    # THEN debug is off
    assert env.debug is False


def test_empty_debug_without_secret_key_is_rejected_as_debug_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # GIVEN DJANGO_DEBUG set to an empty string and no secret key
    monkeypatch.setenv("DJANGO_DEBUG", "")

    # WHEN the settings are built
    # THEN it fails like debug off, not with a development key
    with pytest.raises(ValidationError):
        Env(_env_file=None)


def test_unknown_debug_value_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    # GIVEN DJANGO_DEBUG set to a value that is not a boolean
    monkeypatch.setenv("DJANGO_DEBUG", "maybe")
    monkeypatch.setenv("DJANGO_SECRET_KEY", "given-key")

    # WHEN the settings are built
    # THEN validation fails
    with pytest.raises(ValidationError):
        Env(_env_file=None)


def test_allowed_hosts_json_list_is_parsed(monkeypatch: pytest.MonkeyPatch) -> None:
    # GIVEN DJANGO_ALLOWED_HOSTS as a JSON list
    monkeypatch.setenv("DJANGO_ALLOWED_HOSTS", '["a","b"]')
    monkeypatch.setenv("DJANGO_SECRET_KEY", "given-key")

    # WHEN the settings are built
    env = Env(_env_file=None)

    # THEN the hosts are read in order
    assert env.allowed_hosts == ["a", "b"]


def test_unset_allowed_hosts_is_an_empty_list(monkeypatch: pytest.MonkeyPatch) -> None:
    # GIVEN DJANGO_ALLOWED_HOSTS unset
    monkeypatch.setenv("DJANGO_SECRET_KEY", "given-key")

    # WHEN the settings are built
    env = Env(_env_file=None)

    # THEN no host is allowed
    assert env.allowed_hosts == []


def test_database_config_takes_name_user_password_host_and_port_from_the_url() -> None:
    # GIVEN a SQLAlchemy-style Postgres URL
    url = "postgresql+psycopg://user:pw@host:5432/name"

    # WHEN it is turned into a Django database entry
    config = database_config(url, search_path="mart,public")

    # THEN each part lands in its key, and the port is a string
    assert config["ENGINE"] == "django.db.backends.postgresql"
    assert config["NAME"] == "name"
    assert config["USER"] == "user"
    assert config["PASSWORD"] == "pw"
    assert config["HOST"] == "host"
    assert config["PORT"] == "5432"


def test_database_config_decodes_a_percent_encoded_password() -> None:
    # GIVEN a password with an encoded "@"
    url = "postgresql+psycopg://user:p%40ss@host:5432/name"

    # WHEN it is turned into a Django database entry
    config = database_config(url, search_path="mart,public")

    # THEN the password is decoded
    assert config["PASSWORD"] == "p@ss"


def test_database_config_without_port_has_an_empty_port() -> None:
    # GIVEN a URL without a port
    url = "postgresql+psycopg://user:pw@host/name"

    # WHEN it is turned into a Django database entry
    config = database_config(url, search_path="mart,public")

    # THEN the port is an empty string (Django falls back to the default)
    assert config["PORT"] == ""


def test_database_config_puts_search_path_into_connection_options() -> None:
    # GIVEN a URL and a search path
    url = "postgresql+psycopg://user:pw@host:5432/name"

    # WHEN it is turned into a Django database entry
    config = database_config(url, search_path="mart,public")

    # THEN the search path is set as a connection option
    assert config["OPTIONS"] == {"options": "-c search_path=mart,public"}


def test_database_config_rejects_a_non_postgresql_url() -> None:
    # GIVEN a URL of another database
    url = "mysql://user:pw@host:3306/name"

    # WHEN it is turned into a Django database entry
    # THEN it is rejected
    with pytest.raises(ValueError):
        database_config(url, search_path="mart,public")


def test_database_url_is_read_from_eonje_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    # GIVEN EONJE_DATABASE_URL and a secret key
    monkeypatch.setenv("EONJE_DATABASE_URL", "postgresql+psycopg://a:b@db:5432/x")
    monkeypatch.setenv("DJANGO_SECRET_KEY", "given-key")

    # WHEN the settings are built
    env = Env(_env_file=None)

    # THEN the URL is the one given
    assert env.database_url.get_secret_value() == "postgresql+psycopg://a:b@db:5432/x"


def test_django_database_url_is_not_read(monkeypatch: pytest.MonkeyPatch) -> None:
    # GIVEN only DJANGO_DATABASE_URL and a secret key
    monkeypatch.setenv("DJANGO_DATABASE_URL", "postgresql+psycopg://a:b@other:5432/x")
    monkeypatch.setenv("DJANGO_SECRET_KEY", "given-key")

    # WHEN the settings are built
    env = Env(_env_file=None)

    # THEN the URL is not taken from it
    assert "other" not in env.database_url.get_secret_value()


def test_database_url_does_not_appear_in_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    # GIVEN a database URL with a password
    monkeypatch.setenv("EONJE_DATABASE_URL", "postgresql+psycopg://a:very-secret-pw@db:5432/x")
    monkeypatch.setenv("DJANGO_SECRET_KEY", "given-key")

    # WHEN the settings are built and rendered with repr
    text = repr(Env(_env_file=None))

    # THEN neither the URL nor its password is shown
    assert "very-secret-pw" not in text
    assert "db:5432" not in text


_DB_URL_PARTS = {
    "user": "leakuser7f3a",
    "password": "leakpw9c1e",
    "host": "leakhost4b2d",
    "port": "6543",
    "name": "leakdb8e5f",
}
_DB_URL = (
    f"postgresql+psycopg://{_DB_URL_PARTS['user']}:{_DB_URL_PARTS['password']}"
    f"@{_DB_URL_PARTS['host']}:{_DB_URL_PARTS['port']}/{_DB_URL_PARTS['name']}"
)


def _error_text(exc: BaseException) -> str:
    # The message plus the whole traceback chain, as it would reach a deploy log
    return str(exc) + "\n" + "".join(traceback.format_exception(exc))


def test_missing_secret_key_error_does_not_contain_any_part_of_the_database_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # GIVEN no secret key, debug off, and a database URL with distinctive parts
    monkeypatch.setenv("EONJE_DATABASE_URL", _DB_URL)

    # WHEN the settings are built
    with pytest.raises(ValidationError) as excinfo:
        Env(_env_file=None)

    # THEN the error shows neither the URL nor any of its parts
    text = _error_text(excinfo.value)
    assert _DB_URL not in text
    for part in _DB_URL_PARTS.values():
        assert part not in text


def test_missing_secret_key_error_says_the_secret_key_is_empty() -> None:
    # GIVEN no secret key and debug off
    # WHEN the settings are built
    with pytest.raises(ValidationError) as excinfo:
        Env(_env_file=None)

    # THEN the error names the empty secret key
    assert "DJANGO_SECRET_KEY is empty" in str(excinfo.value)


def test_malformed_allowed_hosts_error_does_not_contain_the_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # GIVEN DJANGO_ALLOWED_HOSTS that is not JSON, and a secret key
    monkeypatch.setenv("DJANGO_ALLOWED_HOSTS", "leakhosts-not-json-2a9d")
    monkeypatch.setenv("DJANGO_SECRET_KEY", "given-key")

    # WHEN the settings are built
    # (ValueError covers both pydantic's ValidationError and pydantic-settings' SettingsError)
    with pytest.raises(ValueError) as excinfo:
        Env(_env_file=None)

    # THEN the error does not echo the given value
    assert "leakhosts-not-json-2a9d" not in _error_text(excinfo.value)
