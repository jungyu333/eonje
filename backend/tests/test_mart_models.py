from typing import Any

import pytest
from django.db import IntegrityError, models, transaction

from mart.models import AggOccupancyHourly, AggStationHourly, Charger, Station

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
    return model._default_manager.create(**keys, **_measures(**overrides))


CELL_MODELS = [AggOccupancyHourly, AggStationHourly]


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


@pytest.mark.parametrize(
    ("model", "table"),
    [
        (Station, "station"),
        (Charger, "charger"),
        (AggOccupancyHourly, "agg_occupancy_hourly"),
        (AggStationHourly, "agg_station_hourly"),
    ],
)
def test_model_uses_the_table_name_shared_with_the_pipeline(
    model: type[models.Model], table: str
) -> None:
    # GIVEN a mart model
    # WHEN its table name is read
    # THEN it is the fixed name the aggregation job writes to
    assert model._meta.db_table == table
