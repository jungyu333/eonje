import json
from datetime import UTC, date, datetime
from typing import Any

import pytest
from django.db import models
from rest_framework import serializers
from rest_framework.renderers import JSONRenderer

from mart.models import AggPeriod, Charger, Station
from stations.codes import StatusGroup
from stations.occupancy import Slot
from stations.selectors import (
    ChargerDetail,
    ChargerStatus,
    StationDetail,
    _assemble,
    _station_row,
)
from stations.sentences import DaySentence, Kind, Sentence
from stations.serializers import (
    ChargerSerializer,
    ChargerStatusSerializer,
    DaySentenceSerializer,
    SentenceSerializer,
    StationDetailSerializer,
    StationRowSerializer,
    SummarySerializer,
)

# No DB: the result objects are built from unsaved model objects. Status codes and the full key
# sets are covered through HTTP by test_station_detail_api.py and test_station_list_api.py.

STAT_ID = "ME000001"
OBSERVED_AT = datetime(2026, 12, 15, 3, 0, tzinfo=UTC)
# 2026-12-15 is a Tuesday. 11:30 UTC is 20:30 KST on the same day
NOW = datetime(2026, 12, 15, 11, 30, tzinfo=UTC)
TUESDAY_20H = Slot(dow=2, hour=20)
PERIOD = AggPeriod(
    period_start=date(2026, 11, 16),
    period_end=date(2026, 12, 13),
    weeks=4,
    computed_at=datetime(2026, 12, 13, 18, 30, tzinfo=UTC),
    min_observable_weeks=2,
)
BUSY = Sentence(kind=Kind.BUSY, text="text-v", highlight=None)


def _all_null(model: type[models.Model]) -> dict[str, None]:
    """Every nullable column of the model set to None, read from the model so none is missed."""
    return {field.attname: None for field in model._meta.concrete_fields if field.null}


def _charger_detail(**columns: Any) -> ChargerDetail:
    return ChargerDetail(
        charger=Charger(station_id=STAT_ID, charger_id="01", **columns),
        connector_label=None,
        status=None,
    )


def _detail_without_aggregates(
    station: Station, chargers: list[Charger], period: AggPeriod | None = None
) -> StationDetail:
    return _assemble(station, chargers, [], period, [], [], now=NOW)


def _body(serializer: serializers.BaseSerializer[Any]) -> dict[str, Any]:
    """What the client reads: the serializer's data after a round trip through JSON."""
    body: dict[str, Any] = json.loads(JSONRenderer().render(serializer.data))
    return body


# --- null values keep their keys ---


def test_station_with_every_nullable_column_empty_gives_null_for_each_field() -> None:
    # GIVEN a station whose nullable columns are all None
    station = Station(stat_id=STAT_ID, **_all_null(Station))
    detail = _detail_without_aggregates(station, [])

    # WHEN its detail is serialized
    body = _body(StationDetailSerializer(detail))

    # THEN every field read from those columns is there and null
    fields = (
        "name",
        "address",
        "address_detail",
        "location",
        "lat",
        "lng",
        "sido_code",
        "sigungu_code",
        "opening_hours",
        "free_parking",
        "restricted",
        "restriction",
        "restriction_detail",
        "note",
    )
    assert {field: body[field] for field in fields} == dict.fromkeys(fields)
    assert body["facility"] == {"code": None, "label": None, "detail_code": None}
    assert body["operator"] == {"id": None, "name": None, "phone": None}


def test_charger_with_every_nullable_column_empty_gives_null_for_each_field() -> None:
    # GIVEN a station whose only charger has None in all its nullable columns
    charger = Charger(station_id=STAT_ID, charger_id="01", **_all_null(Charger))
    detail = _detail_without_aggregates(Station(stat_id=STAT_ID), [charger])

    # WHEN the station's detail is serialized
    body = _body(StationDetailSerializer(detail))

    # THEN the charger keeps every key with null, and so does the output range
    assert body["chargers"] == [
        {
            "id": "01",
            "connector": {"code": None, "label": None},
            "output_kw": None,
            "speed": None,
            "charging_method": None,
            "floor": {"type": None, "number": None},
            "status": None,
        }
    ]
    assert body["output_kw"] == {"min": None, "max": None}


@pytest.mark.parametrize("period", [None, PERIOD], ids=["no-period", "period-without-rows"])
def test_detail_without_aggregates_has_null_days_occupancy_and_speed_patterns(
    period: AggPeriod | None,
) -> None:
    # GIVEN a station with a fast and a slow charger but no aggregate rows
    chargers = [
        Charger(station_id=STAT_ID, charger_id="01", speed="fast"),
        Charger(station_id=STAT_ID, charger_id="02", speed="slow"),
    ]
    detail = _detail_without_aggregates(Station(stat_id=STAT_ID), chargers, period)

    # WHEN its detail is serialized
    body = _body(StationDetailSerializer(detail))

    # THEN the pattern fields are null, and by_speed stays an object holding both keys
    assert body["days"] is None
    assert body["occupancy"] is None
    assert body["by_speed"] == {"fast": None, "slow": None}


def test_charger_never_observed_has_a_null_status() -> None:
    # GIVEN a charger that was never observed
    charger = _charger_detail(speed="fast")

    # WHEN it is serialized
    body = _body(ChargerSerializer(charger))

    # THEN its status is null
    assert body["status"] is None


def test_charger_of_unknown_speed_has_a_null_speed() -> None:
    # GIVEN a charger whose speed is not known
    charger = _charger_detail(speed=None)

    # WHEN it is serialized
    body = _body(ChargerSerializer(charger))

    # THEN its speed is null
    assert body["speed"] is None


def test_list_row_without_aggregates_has_null_occupancy_not_an_object() -> None:
    # GIVEN a list row of a station with no aggregate rows today
    row = _station_row(
        Station(stat_id=STAT_ID),
        {"fast": 1},
        [],
        PERIOD,
        slot=TUESDAY_20H,
        speed=None,
        abnormal_count=0,
        occupied_seconds=0,
    )

    # WHEN the row is serialized
    body = _body(StationRowSerializer(row))

    # THEN occupancy itself is null, not an object of nulls
    assert body["occupancy"] is None


# --- strings with a fixed set of values ---


@pytest.mark.parametrize(
    "serializer",
    [
        SentenceSerializer(BUSY),
        DaySentenceSerializer(DaySentence(dow=1, sentence=BUSY)),
        SummarySerializer(BUSY),
    ],
    ids=["sentence", "day", "summary"],
)
def test_kind_goes_out_as_its_string(serializer: serializers.BaseSerializer[Any]) -> None:
    # GIVEN a busy sentence in each place a sentence is served
    # WHEN it is serialized
    body = _body(serializer)

    # THEN its kind is the plain string
    assert body["kind"] == "busy"


def test_group_goes_out_as_its_string() -> None:
    # GIVEN the status of a charger in use
    status = ChargerStatus(
        status_code="3", label="충전중", group=StatusGroup.OCCUPIED, observed_at=OBSERVED_AT
    )

    # WHEN it is serialized
    body = _body(ChargerStatusSerializer(status))

    # THEN its group is the plain string
    assert body["group"] == "occupied"


def test_speed_goes_out_as_the_stored_value_not_its_label() -> None:
    # GIVEN a charger whose speed is read from the mart as "fast"
    charger = _charger_detail(speed="fast")

    # WHEN it is serialized
    body = _body(ChargerSerializer(charger))

    # THEN its speed is that value, not the display label "Fast"
    assert body["speed"] == "fast"


@pytest.mark.parametrize(
    "serializer_class", [SentenceSerializer, DaySentenceSerializer, SummarySerializer]
)
def test_every_sentence_kind_is_a_declared_choice_of_kind(
    serializer_class: type[serializers.Serializer[Any]],
) -> None:
    # GIVEN the kind field of each serializer that serves a sentence
    field = serializer_class().fields["kind"]
    assert isinstance(field, serializers.ChoiceField)

    # WHEN its declared choices are compared with the kinds the rules can produce
    missing = {kind.value for kind in Kind} - set(field.choices)

    # THEN none is missing
    assert missing == set()


def test_every_status_group_is_a_declared_choice_of_group() -> None:
    # GIVEN the group field of a charger's status
    field = ChargerStatusSerializer().fields["group"]
    assert isinstance(field, serializers.ChoiceField)

    # WHEN its declared choices are compared with the groups the code table can produce
    missing = {group.value for group in StatusGroup} - set(field.choices)

    # THEN none is missing
    assert missing == set()
