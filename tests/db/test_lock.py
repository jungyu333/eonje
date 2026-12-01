"""DB tests for eonje.storage.postgres.lock: advisory_lock (real Postgres).

An advisory lock is held by a Postgres session and is reentrant within it, so "another holder" must
be a different session: `other_engine` is a second engine on the same URL. The lock is
database-wide, not per schema, so every test uses its own uuid-based name and cannot collide with
another test, another run, or a real job on the same database.
"""

import re
import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, create_engine, text

from eonje.storage.postgres.lock import LockNotAvailableError, advisory_lock

pytestmark = pytest.mark.db


class _BlockError(Exception):
    """Raised by a test inside the lock block; never raised by the code under test."""


def _new_lock_name() -> str:
    return f"test_lock_{uuid.uuid4().hex}"


@pytest.fixture
def other_engine(engine: Engine) -> Iterator[Engine]:
    """A second engine on the same URL: its connections are separate Postgres sessions."""
    eng = create_engine(engine.url, connect_args={"connect_timeout": 5})
    yield eng
    eng.dispose()


@pytest.fixture
def lock_name() -> str:
    return _new_lock_name()


def test_other_engine_gets_lock_not_available_while_the_lock_is_held(
    engine: Engine, other_engine: Engine, lock_name: str
) -> None:
    # GIVEN one engine holding the lock (contexts are entered left to right)
    # WHEN another engine tries to take the same name
    # THEN it fails at once with LockNotAvailableError naming the lock
    entered: list[str] = []
    with (
        advisory_lock(engine, lock_name),
        pytest.raises(LockNotAvailableError, match=re.escape(lock_name)),
        advisory_lock(other_engine, lock_name),
    ):
        entered.append("other")

    # AND the other engine's block never runs
    assert entered == []


def test_two_engines_can_hold_locks_with_different_names_at_the_same_time(
    engine: Engine, other_engine: Engine, lock_name: str
) -> None:
    # GIVEN a second, different name
    other_name = _new_lock_name()
    entered: list[str] = []

    # WHEN one engine holds the first name and another engine takes the second inside it
    with advisory_lock(engine, lock_name), advisory_lock(other_engine, other_name):
        entered.append("both")

    # THEN both were held together
    assert entered == ["both"]


def test_other_engine_can_take_the_lock_after_the_block_ends(
    engine: Engine, other_engine: Engine, lock_name: str
) -> None:
    # GIVEN one engine that took the lock and left the block normally
    with advisory_lock(engine, lock_name):
        pass

    # WHEN another engine takes the same name
    entered: list[str] = []
    with advisory_lock(other_engine, lock_name):
        entered.append("other")

    # THEN it gets the lock
    assert entered == ["other"]


def test_exception_in_the_block_propagates_unchanged(engine: Engine, lock_name: str) -> None:
    # GIVEN an error raised inside the lock block
    error = _BlockError("task failed")

    # WHEN the block raises it
    with pytest.raises(_BlockError) as excinfo, advisory_lock(engine, lock_name):
        raise error

    # THEN the very same exception comes out of the context manager
    assert excinfo.value is error


def test_exception_in_the_block_releases_the_lock(
    engine: Engine, other_engine: Engine, lock_name: str
) -> None:
    # GIVEN one engine whose lock block failed with an exception
    with pytest.raises(_BlockError), advisory_lock(engine, lock_name):
        raise _BlockError("task failed")

    # WHEN another engine takes the same name
    entered: list[str] = []
    with advisory_lock(other_engine, lock_name):
        entered.append("other")

    # THEN it gets the lock
    assert entered == ["other"]


def test_same_engine_can_take_and_release_the_same_lock_several_times_in_a_row(
    engine: Engine, other_engine: Engine, lock_name: str
) -> None:
    # GIVEN one engine (its pool hands the same session back, where advisory locks would stack)
    entered: list[int] = []

    # WHEN it takes and releases the same name three times in a row
    for n in range(3):
        with advisory_lock(engine, lock_name):
            entered.append(n)

    # THEN every round got the lock
    assert entered == [0, 1, 2]

    # AND nothing is left held: another engine can take the name afterwards
    with advisory_lock(other_engine, lock_name):
        entered.append(3)
    assert entered == [0, 1, 2, 3]


def test_same_engine_can_run_a_query_inside_the_block(engine: Engine, lock_name: str) -> None:
    # GIVEN the lock held through an engine
    with advisory_lock(engine, lock_name), engine.connect() as conn:
        # WHEN the same engine runs a query inside the block
        got = conn.execute(text("SELECT 1")).scalar_one()

    # THEN the query returns normally
    assert got == 1
