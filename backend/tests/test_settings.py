import pytest
from pydantic import ValidationError

from config.settings import Env


@pytest.fixture(autouse=True)
def _clear_django_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("DJANGO_DEBUG", "DJANGO_SECRET_KEY", "DJANGO_ALLOWED_HOSTS"):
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
