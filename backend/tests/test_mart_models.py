from datetime import UTC, date, datetime
from typing import Any

import pytest
from django.db import IntegrityError, models, transaction

from mart.models import (
    AggOccupancyHourly,
    AggPeriod,
    AggStationHourly,
    AggStationSpeedHourly,
    Charger,
    Station,
)

STAT_ID = "ME000001"


def _measures(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "dow": 1,
        "hour": 0,
        "occupied_seconds": 1800,
        "observable_seconds": 3600,
        "observable_weeks": 4,
        "session_count": 2,
        "avg_session_seconds": 900,
    }
    values.update(overrides)
    return values


def _create_cell(model: type[models.Model], **overrides: Any) -> models.Model:
    keys: dict[str, Any] = {"station_id": STAT_ID}
    if model is AggOccupancyHourly:
        keys["charger_id"] = "01"
    elif model is AggStationSpeedHourly:
        keys["speed"] = "fast"
    return model._default_manager.create(**keys, **_measures(**overrides))


def _create_speed_cell(
    speed: str | None, station_id: str = STAT_ID, **overrides: Any
) -> AggStationSpeedHourly:
    # Keys go through a dict so that an invalid speed (None) reaches the database unchecked
    keys: dict[str, Any] = {"station_id": station_id, "speed": speed}
    return AggStationSpeedHourly.objects.create(**keys, **_measures(**overrides))


CELL_MODELS = [AggOccupancyHourly, AggStationHourly, AggStationSpeedHourly]


def _period(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "period_start": date(2026, 11, 16),
        "period_end": date(2026, 12, 13),
        "weeks": 4,
        "computed_at": datetime(2026, 12, 13, 18, 30, tzinfo=UTC),
        "min_observable_weeks": 2,
    }
    values.update(overrides)
    return values


# The period the next daily run would write: one week later than _period()
_NEXT_PERIOD = _period(
    period_start=date(2026, 11, 23),
    period_end=date(2026, 12, 20),
    computed_at=datetime(2026, 12, 20, 18, 30, tzinfo=UTC),
)


@pytest.mark.django_db
def test_inserting_the_same_charger_twice_raises_integrity_error() -> None:
    # GIVEN a charger (stat_id, charger_id) already stored
    Charger.objects.create(station_id=STAT_ID, charger_id="01")

    # WHEN the same key is inserted again
    # THEN the unique constraint rejects it
    with pytest.raises(IntegrityError), transaction.atomic():
        Charger.objects.create(station_id=STAT_ID, charger_id="01")


@pytest.mark.django_db
def test_inserting_the_same_charger_hourly_cell_twice_raises_integrity_error() -> None:
    # GIVEN a charger cell (stat_id, charger_id, dow, hour) already stored
    _create_cell(AggOccupancyHourly, dow=3, hour=14)

    # WHEN the same cell is inserted again
    # THEN the unique constraint rejects it
    with pytest.raises(IntegrityError), transaction.atomic():
        _create_cell(AggOccupancyHourly, dow=3, hour=14)


@pytest.mark.django_db
def test_inserting_the_same_station_hourly_cell_twice_raises_integrity_error() -> None:
    # GIVEN a station cell (stat_id, dow, hour) already stored
    _create_cell(AggStationHourly, dow=3, hour=14)

    # WHEN the same cell is inserted again
    # THEN the unique constraint rejects it
    with pytest.raises(IntegrityError), transaction.atomic():
        _create_cell(AggStationHourly, dow=3, hour=14)


@pytest.mark.django_db
def test_inserting_the_same_station_speed_hourly_cell_twice_raises_integrity_error() -> None:
    # GIVEN a station speed cell (stat_id, speed, dow, hour) already stored
    _create_speed_cell("fast", dow=3, hour=14)

    # WHEN the same cell is inserted again
    # THEN the unique constraint rejects it
    with (
        pytest.raises(IntegrityError, match="agg_station_speed_hourly_key_uniq"),
        transaction.atomic(),
    ):
        _create_speed_cell("fast", dow=3, hour=14)


@pytest.mark.django_db
def test_station_speed_cells_differing_only_in_speed_are_both_stored() -> None:
    # GIVEN the fast cell of a station, dow and hour already stored
    _create_speed_cell("fast", dow=3, hour=14)

    # WHEN the slow cell of the same station, dow and hour is inserted
    _create_speed_cell("slow", dow=3, hour=14)

    # THEN both rows are stored
    speeds = sorted(
        AggStationSpeedHourly.objects.filter(station_id=STAT_ID, dow=3, hour=14).values_list(
            "speed", flat=True
        )
    )
    assert speeds == ["fast", "slow"]


@pytest.mark.django_db
@pytest.mark.parametrize("speed", ["fast", "slow"])
def test_station_speed_cell_with_a_known_speed_is_stored(speed: str) -> None:
    # GIVEN a speed the aggregation job writes (the same values as charger.speed)
    # WHEN a station speed cell with it is inserted
    _create_speed_cell(speed)

    # THEN the row is stored with that speed
    stored = AggStationSpeedHourly.objects.values_list("speed", flat=True).get()
    assert stored == speed


@pytest.mark.django_db
@pytest.mark.parametrize("speed", ["medium", "FAST", ""], ids=["medium", "upper-case", "empty"])
def test_station_speed_cell_with_a_speed_other_than_fast_or_slow_raises_integrity_error(
    speed: str,
) -> None:
    # GIVEN a speed that is neither fast nor slow
    # WHEN a station speed cell with it is inserted
    # THEN the check constraint rejects it
    with (
        pytest.raises(IntegrityError, match="agg_station_speed_hourly_speed_known"),
        transaction.atomic(),
    ):
        _create_speed_cell(speed)


@pytest.mark.django_db
def test_station_speed_cell_with_null_speed_raises_integrity_error() -> None:
    # GIVEN no speed (NULL), as for chargers whose output is unknown and so belong to no group
    # WHEN a station speed cell with it is inserted
    # THEN the not-null constraint rejects it
    with pytest.raises(IntegrityError), transaction.atomic():
        _create_speed_cell(None)


@pytest.mark.django_db
def test_station_speed_cell_pointing_to_a_missing_station_is_stored() -> None:
    # GIVEN no station with the cell's stat_id
    assert not Station.objects.filter(stat_id="MISSING1").exists()

    # WHEN a station speed cell referring to it is inserted
    _create_speed_cell("fast", station_id="MISSING1")

    # THEN the row is stored, because there is no database foreign key constraint
    assert AggStationSpeedHourly.objects.filter(station_id="MISSING1").exists()


@pytest.mark.django_db
@pytest.mark.parametrize("model", CELL_MODELS)
@pytest.mark.parametrize("dow", [0, 8])
def test_dow_outside_1_to_7_raises_integrity_error(model: type[models.Model], dow: int) -> None:
    # GIVEN a day of week outside ISO 1 (Mon) .. 7 (Sun)
    # WHEN a cell with it is inserted
    # THEN the check constraint rejects it
    with pytest.raises(IntegrityError), transaction.atomic():
        _create_cell(model, dow=dow)


@pytest.mark.django_db
@pytest.mark.parametrize("model", CELL_MODELS)
@pytest.mark.parametrize("dow", [1, 7])
def test_dow_at_the_ends_of_1_to_7_is_stored(model: type[models.Model], dow: int) -> None:
    # GIVEN a day of week at either end of the ISO range
    # WHEN a cell with it is inserted
    _create_cell(model, dow=dow)

    # THEN the row is stored
    assert model._default_manager.filter(dow=dow).count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("model", CELL_MODELS)
def test_hour_24_raises_integrity_error(model: type[models.Model]) -> None:
    # GIVEN hour 24, outside KST 0..23
    # WHEN a cell with it is inserted
    # THEN the check constraint rejects it
    with pytest.raises(IntegrityError), transaction.atomic():
        _create_cell(model, hour=24)


@pytest.mark.django_db
@pytest.mark.parametrize("model", CELL_MODELS)
@pytest.mark.parametrize("hour", [0, 23])
def test_hour_at_the_ends_of_0_to_23_is_stored(model: type[models.Model], hour: int) -> None:
    # GIVEN an hour at either end of 0..23
    # WHEN a cell with it is inserted
    _create_cell(model, hour=hour)

    # THEN the row is stored
    assert model._default_manager.filter(hour=hour).count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("model", CELL_MODELS)
def test_negative_occupied_seconds_raises_integrity_error(model: type[models.Model]) -> None:
    # GIVEN a negative occupied time
    # WHEN a cell with it is inserted
    # THEN the database rejects it
    with pytest.raises(IntegrityError), transaction.atomic():
        _create_cell(model, occupied_seconds=-1)


@pytest.mark.django_db
@pytest.mark.parametrize("model", CELL_MODELS)
def test_avg_session_seconds_can_be_null(model: type[models.Model]) -> None:
    # GIVEN a cell with no sessions, so no average session length
    # WHEN it is inserted with avg_session_seconds NULL
    _create_cell(model, session_count=0, avg_session_seconds=None)

    # THEN the row is stored with NULL
    stored = model._default_manager.values_list("avg_session_seconds", flat=True).get()
    assert stored is None


@pytest.mark.django_db
def test_charger_pointing_to_a_missing_station_is_stored() -> None:
    # GIVEN no station with the charger's stat_id
    assert not Station.objects.filter(stat_id="MISSING1").exists()

    # WHEN a charger referring to it is inserted
    Charger.objects.create(station_id="MISSING1", charger_id="01")

    # THEN the row is stored, because there is no database foreign key constraint
    assert Charger.objects.filter(station_id="MISSING1", charger_id="01").exists()


@pytest.mark.django_db
def test_charger_station_follows_to_the_stored_station() -> None:
    # GIVEN a station and a charger that belongs to it
    Station.objects.create(stat_id=STAT_ID, stat_nm="Test station")
    Charger.objects.create(station_id=STAT_ID, charger_id="01")

    # WHEN the charger is read and its station followed
    charger = Charger.objects.get(station_id=STAT_ID, charger_id="01")

    # THEN the station is the stored one
    assert charger.station.stat_id == STAT_ID
    assert charger.station.stat_nm == "Test station"


@pytest.mark.django_db
def test_station_chargers_returns_the_chargers_of_that_station() -> None:
    # GIVEN a station with two chargers and a charger of another station
    station = Station.objects.create(stat_id=STAT_ID)
    Charger.objects.create(station_id=STAT_ID, charger_id="01")
    Charger.objects.create(station_id=STAT_ID, charger_id="02")
    Charger.objects.create(station_id="OTHER001", charger_id="01")

    # WHEN the station's chargers are read
    charger_ids = sorted(station.chargers.values_list("charger_id", flat=True))

    # THEN only that station's chargers are returned
    assert charger_ids == ["01", "02"]


@pytest.mark.django_db
@pytest.mark.parametrize("speed", ["fast", "slow"])
def test_charger_with_a_known_speed_is_stored(speed: str) -> None:
    # GIVEN a speed the copy-dims job derives from output_kw
    # WHEN a charger with it is inserted
    Charger.objects.create(station_id=STAT_ID, charger_id="01", speed=speed)

    # THEN the row is stored with that speed
    stored = Charger.objects.values_list("speed", flat=True).get()
    assert stored == speed


@pytest.mark.django_db
def test_charger_inserted_without_speed_is_stored_with_null_speed() -> None:
    # GIVEN a charger with unknown output, so no speed is given
    # WHEN it is inserted without speed
    Charger.objects.create(station_id=STAT_ID, charger_id="01")

    # THEN the row is stored with NULL speed
    stored = Charger.objects.values_list("speed", flat=True).get()
    assert stored is None


@pytest.mark.django_db
@pytest.mark.parametrize("speed", ["medium", ""], ids=["medium", "empty"])
def test_charger_speed_other_than_fast_or_slow_raises_integrity_error(speed: str) -> None:
    # GIVEN a speed that is neither fast nor slow
    # WHEN a charger with it is inserted
    # THEN the check constraint rejects it
    with pytest.raises(IntegrityError), transaction.atomic():
        Charger.objects.create(station_id=STAT_ID, charger_id="01", speed=speed)


def test_charger_speed_values_are_exactly_fast_and_slow() -> None:
    # GIVEN the speed values the copy-dims job writes (design.md section 6)
    # WHEN the model's speed choices are read
    values = sorted(Charger.Speed.values)

    # THEN they are exactly fast and slow
    assert values == ["fast", "slow"]


@pytest.mark.django_db
def test_period_starting_and_ending_on_the_same_day_is_stored() -> None:
    # GIVEN a one-day period (period_end is part of the period)
    day = date(2026, 12, 13)

    # WHEN it is inserted
    AggPeriod.objects.create(**_period(period_start=day, period_end=day))

    # THEN the row is stored
    assert AggPeriod.objects.filter(period_start=day, period_end=day).count() == 1


@pytest.mark.django_db
def test_period_starting_after_its_end_raises_integrity_error() -> None:
    # GIVEN a period whose start is one day after its end
    # WHEN it is inserted
    # THEN the check constraint rejects it
    with pytest.raises(IntegrityError), transaction.atomic():
        AggPeriod.objects.create(
            **_period(period_start=date(2026, 12, 14), period_end=date(2026, 12, 13))
        )


@pytest.mark.django_db
def test_period_with_zero_weeks_raises_integrity_error() -> None:
    # GIVEN a period covering zero weeks
    # WHEN it is inserted
    # THEN the check constraint rejects it
    with pytest.raises(IntegrityError), transaction.atomic():
        AggPeriod.objects.create(**_period(weeks=0))


@pytest.mark.django_db
def test_inserting_a_second_period_row_raises_integrity_error() -> None:
    # GIVEN one period row already stored
    AggPeriod.objects.create(**_period())

    # WHEN another valid row for a different period is inserted
    # THEN the single-row constraint rejects it
    with (
        pytest.raises(IntegrityError, match="agg_period_single_row"),
        transaction.atomic(),
    ):
        AggPeriod.objects.create(**_NEXT_PERIOD)


@pytest.mark.django_db
def test_period_row_can_be_inserted_after_the_stored_one_is_deleted() -> None:
    # GIVEN one period row already stored
    AggPeriod.objects.create(**_period())

    # WHEN it is deleted and a row for the next period is inserted in one transaction
    with transaction.atomic():
        AggPeriod.objects.all().delete()
        AggPeriod.objects.create(**_NEXT_PERIOD)

    # THEN the next period is the only row
    stored = AggPeriod.objects.values_list("period_start", "period_end").get()
    assert stored == (_NEXT_PERIOD["period_start"], _NEXT_PERIOD["period_end"])


@pytest.mark.django_db
def test_period_with_zero_min_observable_weeks_raises_integrity_error() -> None:
    # GIVEN a "not enough data" threshold of zero weeks
    # WHEN a period with it is inserted
    # THEN the check constraint rejects it
    with (
        pytest.raises(IntegrityError, match="agg_period_min_weeks_within_weeks"),
        transaction.atomic(),
    ):
        AggPeriod.objects.create(**_period(weeks=4, min_observable_weeks=0))


@pytest.mark.django_db
def test_period_with_min_observable_weeks_above_weeks_raises_integrity_error() -> None:
    # GIVEN a threshold one week longer than the period
    # WHEN a period with it is inserted
    # THEN the check constraint rejects it
    with (
        pytest.raises(IntegrityError, match="agg_period_min_weeks_within_weeks"),
        transaction.atomic(),
    ):
        AggPeriod.objects.create(**_period(weeks=4, min_observable_weeks=5))


@pytest.mark.django_db
def test_period_with_min_observable_weeks_equal_to_weeks_is_stored() -> None:
    # GIVEN a threshold equal to the number of weeks in the period
    # WHEN a period with it is inserted
    AggPeriod.objects.create(**_period(weeks=4, min_observable_weeks=4))

    # THEN the row is stored with that threshold
    stored = AggPeriod.objects.values_list("weeks", "min_observable_weeks").get()
    assert stored == (4, 4)


@pytest.mark.django_db
def test_stored_period_reads_back_the_values_written() -> None:
    # GIVEN a period row written with explicit values
    written = _period()
    AggPeriod.objects.create(**written)

    # WHEN the row is read back
    stored = AggPeriod.objects.get()

    # THEN dates, weeks and threshold equal the written values
    assert stored.period_start == written["period_start"]
    assert stored.period_end == written["period_end"]
    assert stored.weeks == written["weeks"]
    assert stored.min_observable_weeks == written["min_observable_weeks"]
    # AND computed_at is timezone-aware
    assert stored.computed_at.tzinfo is not None
    assert stored.computed_at.utcoffset() is not None


@pytest.mark.parametrize(
    ("model", "table"),
    [
        (Station, "station"),
        (Charger, "charger"),
        (AggOccupancyHourly, "agg_occupancy_hourly"),
        (AggStationHourly, "agg_station_hourly"),
        (AggStationSpeedHourly, "agg_station_speed_hourly"),
        (AggPeriod, "agg_period"),
    ],
)
def test_model_uses_the_table_name_shared_with_the_pipeline(
    model: type[models.Model], table: str
) -> None:
    # GIVEN a mart model
    # WHEN its table name is read
    # THEN it is the fixed name the aggregation job writes to
    assert model._meta.db_table == table
