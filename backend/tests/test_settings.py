import logging
import logging.config
import re
import sys
import traceback
from collections.abc import Iterator

import pytest
from django.conf import settings
from django.utils.log import DEFAULT_LOGGING
from pydantic import ValidationError

from config.settings import Env, database_config, logging_config


@pytest.fixture(autouse=True)
def _clear_django_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "DJANGO_DEBUG",
        "DJANGO_SECRET_KEY",
        "DJANGO_ALLOWED_HOSTS",
        "DJANGO_LOG_LEVEL",
        "DJANGO_DB_STATEMENT_TIMEOUT_MS",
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


def test_unset_statement_timeout_is_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    # GIVEN DJANGO_DB_STATEMENT_TIMEOUT_MS unset
    monkeypatch.setenv("DJANGO_SECRET_KEY", "given-key")

    # WHEN the settings are built
    env = Env(_env_file=None)

    # THEN the timeout is 0 (no limit)
    assert env.db_statement_timeout_ms == 0


def test_given_statement_timeout_is_used(monkeypatch: pytest.MonkeyPatch) -> None:
    # GIVEN DJANGO_DB_STATEMENT_TIMEOUT_MS=5000
    monkeypatch.setenv("DJANGO_DB_STATEMENT_TIMEOUT_MS", "5000")
    monkeypatch.setenv("DJANGO_SECRET_KEY", "given-key")

    # WHEN the settings are built
    env = Env(_env_file=None)

    # THEN the timeout is 5000 ms
    assert env.db_statement_timeout_ms == 5000


def test_empty_statement_timeout_is_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    # GIVEN DJANGO_DB_STATEMENT_TIMEOUT_MS set to an empty string
    monkeypatch.setenv("DJANGO_DB_STATEMENT_TIMEOUT_MS", "")
    monkeypatch.setenv("DJANGO_SECRET_KEY", "given-key")

    # WHEN the settings are built
    env = Env(_env_file=None)

    # THEN the default 0 is used
    assert env.db_statement_timeout_ms == 0


@pytest.mark.parametrize("value", ["-1", "abc", "5s"])
def test_negative_or_non_numeric_statement_timeout_is_rejected(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    # GIVEN DJANGO_DB_STATEMENT_TIMEOUT_MS that is negative or not a number
    monkeypatch.setenv("DJANGO_DB_STATEMENT_TIMEOUT_MS", value)
    monkeypatch.setenv("DJANGO_SECRET_KEY", "given-key")

    # WHEN the settings are built
    # THEN validation fails
    with pytest.raises(ValidationError):
        Env(_env_file=None)


_URL = "postgresql+psycopg://user:pw@host:5432/name"


def test_database_config_without_statement_timeout_has_no_statement_timeout_option() -> None:
    # GIVEN a URL and no statement timeout
    # WHEN it is turned into a Django database entry
    config = database_config(_URL, search_path="mart,public")

    # THEN the connection options do not set statement_timeout
    assert "statement_timeout" not in str(config["OPTIONS"])


def test_database_config_with_zero_statement_timeout_has_no_statement_timeout_option() -> None:
    # GIVEN a URL and a statement timeout of 0
    # WHEN it is turned into a Django database entry
    config = database_config(_URL, search_path="mart,public", statement_timeout_ms=0)

    # THEN the connection options do not set statement_timeout
    assert "statement_timeout" not in str(config["OPTIONS"])


def test_database_config_with_statement_timeout_sets_it_next_to_search_path() -> None:
    # GIVEN a URL, a search path and a statement timeout of 5000 ms
    # WHEN it is turned into a Django database entry
    config = database_config(_URL, search_path="mart,public", statement_timeout_ms=5000)

    # THEN the connection options set both the search path and the timeout
    options = config["OPTIONS"]
    assert isinstance(options, dict)
    assert options["options"].split() == [
        "-c",
        "search_path=mart,public",
        "-c",
        "statement_timeout=5000",
    ]


def test_database_config_reuses_connections() -> None:
    # GIVEN a URL
    # WHEN it is turned into a Django database entry
    config = database_config(_URL, search_path="mart,public")

    # THEN connections are kept for reuse for some time
    max_age = config["CONN_MAX_AGE"]
    assert isinstance(max_age, int)
    assert max_age > 0


def test_database_config_checks_a_connection_before_reusing_it() -> None:
    # GIVEN a URL
    # WHEN it is turned into a Django database entry
    config = database_config(_URL, search_path="mart,public")

    # THEN health checks are on
    assert config["CONN_HEALTH_CHECKS"] is True


def test_settings_do_not_wrap_requests_in_a_transaction() -> None:
    # GIVEN the loaded Django settings
    # WHEN the default database entry is read
    entry = settings.DATABASES["default"]

    # THEN ATOMIC_REQUESTS is not on (absent means Django's default, off), so a read lock is
    # released with each query and the statement timeout bounds how long it is held
    assert entry.get("ATOMIC_REQUESTS", False) is False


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


def test_unset_log_level_is_info(monkeypatch: pytest.MonkeyPatch) -> None:
    # GIVEN DJANGO_LOG_LEVEL unset
    monkeypatch.setenv("DJANGO_SECRET_KEY", "given-key")

    # WHEN the settings are built
    env = Env(_env_file=None)

    # THEN the level is INFO
    assert env.log_level == "INFO"


def test_given_log_level_is_used(monkeypatch: pytest.MonkeyPatch) -> None:
    # GIVEN DJANGO_LOG_LEVEL=WARNING
    monkeypatch.setenv("DJANGO_LOG_LEVEL", "WARNING")
    monkeypatch.setenv("DJANGO_SECRET_KEY", "given-key")

    # WHEN the settings are built
    env = Env(_env_file=None)

    # THEN the level is WARNING
    assert env.log_level == "WARNING"


def test_empty_log_level_is_info(monkeypatch: pytest.MonkeyPatch) -> None:
    # GIVEN DJANGO_LOG_LEVEL set to an empty string
    monkeypatch.setenv("DJANGO_LOG_LEVEL", "")
    monkeypatch.setenv("DJANGO_SECRET_KEY", "given-key")

    # WHEN the settings are built
    env = Env(_env_file=None)

    # THEN the default INFO is used
    assert env.log_level == "INFO"


@pytest.mark.parametrize("value", ["VERBOSE", "info"])
def test_unknown_or_lowercase_log_level_is_rejected(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    # GIVEN DJANGO_LOG_LEVEL that is not an upper-case level name
    monkeypatch.setenv("DJANGO_LOG_LEVEL", value)
    monkeypatch.setenv("DJANGO_SECRET_KEY", "given-key")

    # WHEN the settings are built
    # THEN validation fails
    with pytest.raises(ValidationError):
        Env(_env_file=None)


_TOUCHED_LOGGERS = ("", "django", "django.server")


@pytest.fixture
def _restore_logging() -> Iterator[None]:
    # dictConfig changes process-wide loggers; put back what the other tests expect
    saved = []
    for name in _TOUCHED_LOGGERS:
        logger = logging.getLogger(name)
        saved.append(
            (logger, list(logger.handlers), logger.level, logger.propagate, logger.disabled)
        )
    try:
        yield
    finally:
        for logger, handlers, level, propagate, disabled in saved:
            logger.handlers = handlers
            logger.setLevel(level)
            logger.propagate = propagate
            logger.disabled = disabled


def _apply_like_django(config: dict[str, object]) -> None:
    # Django applies its DEFAULT_LOGGING first, then settings.LOGGING (django.utils.log)
    logging.config.dictConfig(DEFAULT_LOGGING)
    logging.config.dictConfig(config)


def test_logging_config_sets_root_and_django_loggers_to_the_given_level() -> None:
    # GIVEN the level WARNING
    # WHEN the logging config is built
    config = logging_config("WARNING")

    # THEN both the root and the django logger use it
    assert config["root"]["level"] == "WARNING"
    assert config["loggers"]["django"]["level"] == "WARNING"


@pytest.mark.usefixtures("_restore_logging")
def test_root_logger_has_one_handler_writing_to_stdout(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # GIVEN the logging config applied the way Django applies it
    _apply_like_django(logging_config("WARNING"))

    # WHEN the root logger is inspected
    handlers = logging.getLogger().handlers

    # THEN it has exactly one stream handler, and that stream is standard output
    assert len(handlers) == 1
    handler = handlers[0]
    assert type(handler) is logging.StreamHandler
    assert handler.stream is sys.stdout


@pytest.mark.usefixtures("_restore_logging")
def test_django_logger_has_no_handler_and_propagates_to_root() -> None:
    # GIVEN the logging config applied over Django's defaults (console + mail_admins)
    _apply_like_django(logging_config("WARNING"))

    # WHEN the django logger is inspected
    logger = logging.getLogger("django")

    # THEN no handler of its own is left (no admin mail) and records go up to root
    assert logger.handlers == []
    assert logger.propagate is True


_LOG_LINE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{4} ERROR eonje\.test\.logging request failed$"
)


@pytest.mark.usefixtures("_restore_logging")
def test_logged_exception_is_one_line_of_time_level_logger_message_then_the_stack(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # GIVEN the logging config applied the way Django applies it
    _apply_like_django(logging_config("WARNING"))
    logger = logging.getLogger("eonje.test.logging")

    # WHEN an exception is logged with its stack
    try:
        raise ValueError("boom")
    except ValueError:
        logger.exception("request failed")

    # THEN the first output line is time with offset, level, logger name, message,
    # and the stack follows it
    lines = capsys.readouterr().out.splitlines()
    assert _LOG_LINE.match(lines[0]), lines[0]
    assert lines[1] == "Traceback (most recent call last):"
    assert lines[-1] == "ValueError: boom"


def test_rest_framework_formats_datetimes_to_the_second_in_utc_with_z() -> None:
    # GIVEN the loaded Django settings
    # WHEN the DRF datetime format is read
    datetime_format = settings.REST_FRAMEWORK["DATETIME_FORMAT"]

    # THEN it gives whole seconds and a literal Z
    assert datetime_format == "%Y-%m-%dT%H:%M:%SZ"
