"""충전소 조회. 이 앱의 ORM 쿼리는 전부 여기에 있다.

읽는 함수(station_detail)와 엮는 함수(_assemble)로 나눈다. 읽는 쪽은 키로 따로 읽고 조인하지
않는다. 엮는 쪽은 DB를 읽지 않아 저장하지 않은 모델 객체로 테스트한다.
결과 객체의 이름은 모델의 이름이다. 응답의 이름은 serializers.py에서만 붙인다
(design.md 9장 "조회 API의 규칙", "backend의 층").
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime

from mart.models import AggPeriod, AggStationHourly, Charger, Station
from pipeline.models import ChargerState
from stations import codes, occupancy


@dataclass(frozen=True, slots=True)
class ChargerStatus:
    """충전기가 마지막으로 보고한 상태와 그 뜻."""

    status_code: str | None
    label: str | None
    group: codes.StatusGroup
    observed_at: datetime


@dataclass(frozen=True, slots=True)
class ChargerDetail:
    """충전기 한 대. 상태를 한 번도 보지 못했으면 status는 None이다."""

    charger: Charger
    connector_label: str | None
    status: ChargerStatus | None


@dataclass(frozen=True, slots=True)
class ChargerCount:
    """충전기 수. speed를 모르는 충전기는 total에만 들어간다."""

    total: int
    fast: int
    slow: int


@dataclass(frozen=True, slots=True)
class OutputRange:
    """충전기 출력(kW)의 범위. 출력을 아는 충전기가 없으면 둘 다 None이다."""

    lowest: int | None
    highest: int | None


@dataclass(frozen=True, slots=True)
class Occupancy:
    """충전소의 점유 패턴. cells는 언제나 168칸이고 요일, 시간 순서다."""

    period: AggPeriod
    sessions: occupancy.SessionSummary
    cells: list[occupancy.Cell]


@dataclass(frozen=True, slots=True)
class StationDetail:
    """충전소 상세 응답 하나에 필요한 것 전부. 집계가 없는 충전소는 occupancy가 None이다."""

    station: Station
    facility_label: str | None
    free_parking: bool | None
    restricted: bool | None
    chargers: list[ChargerDetail]
    charger_count: ChargerCount
    output_kw: OutputRange
    now: occupancy.Slot
    occupancy: Occupancy | None


def station_detail(stat_id: str, *, now: datetime) -> StationDetail | None:
    """충전소 하나의 상세. 없는 충전소는 None이다.

    쿼리는 다섯 번이다: 충전소, 충전기, 충전기의 상태, 집계 기간, 집계 행. 집계 기간이 없으면
    집계 행을 읽지 않아 네 번, 없는 충전소는 한 번이다. now는 "지금 칸"을 정하는 시각이다.
    """
    # NUL 문자는 Postgres가 글자 값으로 받지 않는다. 그런 키의 충전소는 있을 수 없다
    if "\x00" in stat_id:
        return None
    station = Station.objects.filter(stat_id=stat_id).first()
    if station is None:
        return None
    # 삭제 표시인 충전기는 뺀다. 충전소의 집계도 그 충전기를 뺀다 (design.md 6장)
    chargers = list(
        Charger.objects.filter(station_id=stat_id).exclude(del_yn="Y").order_by("charger_id")
    )
    # charger_state에는 마트에 없는 충전기도 있다. 충전소의 것을 다 읽고 엮을 때 맞춘다
    states = list(ChargerState.objects.filter(stat_id=stat_id))
    period = AggPeriod.objects.first()
    rows = list(AggStationHourly.objects.filter(station_id=stat_id)) if period is not None else []
    return _assemble(station, chargers, states, period, rows, now=now)


def _assemble(
    station: Station,
    chargers: Sequence[Charger],
    states: Iterable[ChargerState],
    period: AggPeriod | None,
    rows: Sequence[AggStationHourly],
    *,
    now: datetime,
) -> StationDetail:
    """읽은 행들을 결과 객체 하나로 엮는다. DB를 읽지 않는다. chargers의 순서를 지킨다."""
    state_by_charger = {state.charger_id: state for state in states}
    return StationDetail(
        station=station,
        facility_label=codes.facility_label(station.kind),
        free_parking=codes.yes_no(station.parking_free),
        restricted=codes.yes_no(station.limit_yn),
        chargers=[
            _charger_detail(charger, state_by_charger.get(charger.charger_id))
            for charger in chargers
        ],
        charger_count=_count(chargers),
        output_kw=_output_range(chargers),
        now=occupancy.current_slot(now),
        occupancy=_occupancy(period, rows),
    )


def _charger_detail(charger: Charger, state: ChargerState | None) -> ChargerDetail:
    status = None
    if state is not None:
        status = ChargerStatus(
            status_code=state.status_code,
            label=codes.status_label(state.status_code),
            group=codes.status_group(state.status_code),
            observed_at=state.observed_at,
        )
    return ChargerDetail(
        charger=charger,
        connector_label=codes.connector_label(charger.chger_type),
        status=status,
    )


def _count(chargers: Sequence[Charger]) -> ChargerCount:
    return ChargerCount(
        total=len(chargers),
        fast=sum(1 for charger in chargers if charger.speed == Charger.Speed.FAST),
        slow=sum(1 for charger in chargers if charger.speed == Charger.Speed.SLOW),
    )


def _output_range(chargers: Sequence[Charger]) -> OutputRange:
    outputs = [charger.output_kw for charger in chargers if charger.output_kw is not None]
    if not outputs:
        return OutputRange(lowest=None, highest=None)
    return OutputRange(lowest=min(outputs), highest=max(outputs))


def _occupancy(period: AggPeriod | None, rows: Sequence[AggStationHourly]) -> Occupancy | None:
    """집계 기간이 없거나 이 충전소의 집계 행이 없으면 None이다."""
    if period is None or not rows:
        return None
    cells = occupancy.grid(rows, min_observable_weeks=period.min_observable_weeks)
    return Occupancy(
        period=period,
        sessions=occupancy.summarize_sessions(cells),
        cells=cells,
    )
