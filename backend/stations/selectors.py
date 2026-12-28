"""충전소 조회. 이 앱의 ORM 쿼리는 전부 여기에 있다.

읽는 함수(station_detail, station_list, districts, facilities)와 엮는 함수(_assemble,
_station_row, _code_counts)로 나눈다.
읽는 쪽은 키로 따로 읽고 조인하지 않는다.
엮는 쪽은 DB를 읽지 않아 저장하지 않은 모델 객체로 테스트한다.
결과 객체의 이름은 모델의 이름이다. 응답의 이름은 serializers.py에서만 붙인다
(design.md 9장 "조회 API의 규칙", "backend의 층").
"""

from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from django.db.models import Case, Count, Exists, F, OuterRef, Q, QuerySet, Sum, When
from django.db.models.functions import Collate

from mart.models import AggPeriod, AggStationHourly, AggStationSpeedHourly, Charger, Station
from pipeline.models import ChargerState
from stations import codes, occupancy, restrictions, sentences

# 이름을 비교하는 정렬 규칙. DB의 기본 규칙(en_US.utf8)은 한글을 가나다순으로 놓지 않고
# 1만 3천 행의 정렬에 1.7초가 걸린다. 순서는 기호, 숫자, 한글, 영문이다
# (design.md 9장 "목록 조회의 운영 측정")
NAME_COLLATION = "ko-x-icu"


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
class PatternCell:
    """칸 하나와 그 칸의 빈 자리 문장. "부족"인 칸은 문장이 None이다."""

    cell: occupancy.Cell
    free_text: str | None


@dataclass(frozen=True, slots=True)
class Occupancy:
    """충전소의 점유 패턴. cells는 언제나 168칸이고 요일, 시간 순서다."""

    period: AggPeriod
    sessions: occupancy.SessionSummary
    cells: list[PatternCell]


@dataclass(frozen=True, slots=True)
class SpeedPattern:
    """한 종류(급속 또는 완속)의 충전기만으로 만든 패턴. charger_count는 그 종류의 충전기 수다.

    conclusion과 days는 충전소 전체의 것과 같은 규칙을 그 종류의 집계에 쓴 것이다.
    """

    charger_count: int
    conclusion: sentences.Conclusion
    days: list[sentences.DaySentence]
    occupancy: Occupancy


@dataclass(frozen=True, slots=True)
class BySpeed:
    """종류별 패턴. 그 종류의 집계가 없으면 None이다. 출력을 모르는 충전기는 어느 쪽에도 없다."""

    fast: SpeedPattern | None
    slow: SpeedPattern | None


@dataclass(frozen=True, slots=True)
class StationDetail:
    """충전소 상세 응답 하나에 필요한 것 전부. 집계가 없는 충전소는 occupancy가 None이다.

    abnormal_count는 마지막 상태가 비정상인 충전기의 수이고, out_of_service는 죽은 충전소라는
    뜻이다 (occupancy.is_out_of_service). conclusion은 언제나 있고 (죽은 충전소와 집계가 없는
    충전소도 그 문장이 있다), days는 요일마다의 문장 일곱이며 집계가 없으면 None이다.
    restriction은 이용 제한의 문장이고 restricted가 True일 때만 있다.
    """

    station: Station
    facility_label: str | None
    free_parking: bool | None
    restricted: bool | None
    restriction: restrictions.Restriction | None
    chargers: list[ChargerDetail]
    charger_count: ChargerCount
    output_kw: OutputRange
    abnormal_count: int
    out_of_service: bool
    now: occupancy.Slot
    conclusion: sentences.Conclusion
    days: list[sentences.DaySentence] | None
    occupancy: Occupancy | None
    by_speed: BySpeed


@dataclass(frozen=True, slots=True)
class StationRow:
    """목록의 한 줄. today는 오늘 요일의 0시~23시 점유율 24개이고 today_levels는 그 단계다.

    집계가 없는 충전소는 둘 다 None이다. summary는 지금 칸의 한마디이고 언제나 있다.
    speed로 거른 목록에서는 셋 다 그 종류의 충전기만의 값이다.
    abnormal_count와 out_of_service의 뜻은 상세와 같다.
    """

    station: Station
    facility_label: str | None
    restricted: bool | None
    charger_count: ChargerCount
    abnormal_count: int
    out_of_service: bool
    summary: sentences.Sentence
    today: list[float | None] | None
    today_levels: list[int | None] | None


@dataclass(frozen=True, slots=True)
class StationPage:
    """충전소 목록의 한 페이지. count는 거른 뒤의 전체 수다.

    집계를 돌린 적이 없으면 period는 None이고 모든 줄의 today가 None이다.
    """

    count: int
    page: int
    page_size: int
    now: occupancy.Slot
    period: AggPeriod | None
    stations: list[StationRow]


@dataclass(frozen=True, slots=True)
class CodeCount:
    """필터의 선택지 하나: 코드, 그 이름, 그 코드를 가진 충전소의 수.

    표에 없는 코드는 label이 None이다.
    """

    code: str
    label: str | None
    station_count: int


def station_detail(stat_id: str, *, now: datetime) -> StationDetail | None:
    """충전소 하나의 상세. 없는 충전소는 None이다.

    쿼리는 여섯 번이다: 충전소, 충전기, 충전기의 상태, 집계 기간, 집계 행, 종류별 집계 행.
    집계 기간이 없으면 집계 행을 읽지 않아 네 번, 없는 충전소는 한 번이다.
    now는 "지금 칸"을 정하는 시각이다.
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
    rows: list[AggStationHourly] = []
    speed_rows: list[AggStationSpeedHourly] = []
    if period is not None:
        rows = list(AggStationHourly.objects.filter(station_id=stat_id))
        speed_rows = list(AggStationSpeedHourly.objects.filter(station_id=stat_id))
    return _assemble(station, chargers, states, period, rows, speed_rows, now=now)


def _assemble(
    station: Station,
    chargers: Sequence[Charger],
    states: Iterable[ChargerState],
    period: AggPeriod | None,
    rows: Sequence[AggStationHourly],
    speed_rows: Sequence[AggStationSpeedHourly],
    *,
    now: datetime,
) -> StationDetail:
    """읽은 행들을 결과 객체 하나로 엮는다. DB를 읽지 않는다. chargers의 순서를 지킨다.

    speed_rows는 이 충전소의 종류별 집계 행 전부다 (급속과 완속이 섞여 있다).
    """
    charger_count = _count(chargers)
    state_by_charger = {state.charger_id: state for state in states}
    # 마트에 있는(삭제 표시가 아닌) 충전기의 상태만 센다. 상태를 본 적이 없는 충전기는 세지 않는다
    abnormal_count = _abnormal_count(
        state_by_charger[charger.charger_id].status_code
        for charger in chargers
        if charger.charger_id in state_by_charger
    )
    out_of_service = occupancy.is_out_of_service(
        charger_count=len(chargers),
        abnormal_count=abnormal_count,
        # 집계 기간이 없으면 rows가 비어 있다: 찬 시간은 0이다
        occupied_seconds=sum(row.occupied_seconds for row in rows),
    )
    restricted = codes.yes_no(station.limit_yn)
    return StationDetail(
        station=station,
        facility_label=codes.facility_label(station.kind),
        free_parking=codes.yes_no(station.parking_free),
        restricted=restricted,
        # 제한이 아닌 곳에도 글이 있다 (운영에서 1,825곳). 그 글로는 문장을 만들지 않는다
        restriction=(
            restrictions.restriction(station.limit_detail) if restricted is True else None
        ),
        chargers=[
            _charger_detail(charger, state_by_charger.get(charger.charger_id))
            for charger in chargers
        ],
        charger_count=charger_count,
        output_kw=_output_range(chargers),
        abnormal_count=abnormal_count,
        out_of_service=out_of_service,
        now=occupancy.current_slot(now),
        conclusion=_conclusion(period, rows, out_of_service=out_of_service),
        # 집계 기간이 없으면 rows가 비어 있다
        days=_day_sentences(period, rows) if period is not None and rows else None,
        occupancy=_occupancy(period, rows, charger_count.total),
        by_speed=BySpeed(
            fast=_speed_pattern(
                period,
                speed_rows,
                Charger.Speed.FAST,
                charger_count.fast,
                out_of_service=out_of_service,
            ),
            slow=_speed_pattern(
                period,
                speed_rows,
                Charger.Speed.SLOW,
                charger_count.slow,
                out_of_service=out_of_service,
            ),
        ),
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


def _abnormal_count(status_codes: Iterable[str | None]) -> int:
    """상태 코드 가운데 묶음이 비정상인 것의 수. 충전기 한 대에 코드 하나를 받는다."""
    return sum(1 for code in status_codes if codes.status_group(code) is codes.StatusGroup.ABNORMAL)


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


def _speed_pattern(
    period: AggPeriod | None,
    speed_rows: Sequence[AggStationSpeedHourly],
    speed: Charger.Speed,
    charger_count: int,
    *,
    out_of_service: bool,
) -> SpeedPattern | None:
    """종류별 집계 행에서 한 종류의 패턴을 만든다. 그 종류의 행이 없으면 None이다.

    out_of_service는 충전소 전체의 판정이다: 죽은 충전소는 어느 종류로 봐도 죽은 충전소다.
    """
    rows = [row for row in speed_rows if row.speed == speed]
    pattern = _occupancy(period, rows, charger_count)
    if pattern is None:
        return None
    return SpeedPattern(
        charger_count=charger_count,
        conclusion=_conclusion(pattern.period, rows, out_of_service=out_of_service),
        days=_day_sentences(pattern.period, rows),
        occupancy=pattern,
    )


def _conclusion(
    period: AggPeriod | None, rows: Sequence[occupancy.Measures], *, out_of_service: bool
) -> sentences.Conclusion:
    """결론 문장. 집계 기간이 없거나 집계 행이 없어도 있다.

    그때는 기록이 없다는 문장이거나 죽은 충전소라는 문장이다.
    """
    if period is None or not rows:
        return sentences.conclusion(None, out_of_service=out_of_service)
    profiles = sentences.Profiles(
        weekday=_profile(period, rows, occupancy.WEEKDAYS),
        weekend=_profile(period, rows, occupancy.WEEKEND),
        week=_profile(period, rows, occupancy.DAYS),
    )
    return sentences.conclusion(profiles, out_of_service=out_of_service)


def _day_sentences(
    period: AggPeriod, rows: Sequence[occupancy.Measures]
) -> list[sentences.DaySentence]:
    """요일마다의 문장 일곱. 죽은 충전소인지는 보지 않는다: 그런 곳의 패턴은 화면이 쓰지 않는다."""
    return [
        sentences.DaySentence(
            dow=dow, sentence=sentences.day_sentence(_profile(period, rows, [dow]))
        )
        for dow in occupancy.DAYS
    ]


def _profile(
    period: AggPeriod, rows: Sequence[occupancy.Measures], days: Collection[int]
) -> list[float | None]:
    return occupancy.profile(rows, days=days, min_observable_weeks=period.min_observable_weeks)


def _occupancy(
    period: AggPeriod | None, rows: Sequence[occupancy.Measures], charger_count: int
) -> Occupancy | None:
    """집계 기간이 없거나 집계 행이 없으면 None이다. 충전소 전체와 종류별 집계가 함께 쓴다.

    charger_count는 rows가 합친 충전기의 수다. 칸의 빈 자리 문장이 "몇 대 중"에 쓴다.
    """
    if period is None or not rows:
        return None
    cells = occupancy.grid(rows, min_observable_weeks=period.min_observable_weeks)
    return Occupancy(
        period=period,
        sessions=occupancy.summarize_sessions(cells),
        cells=[
            PatternCell(cell=cell, free_text=sentences.free_text(cell.rate, charger_count))
            for cell in cells
        ],
    )


def station_list(
    *,
    zscodes: Sequence[str] = (),
    kinds: Sequence[str] = (),
    speed: Charger.Speed | None = None,
    restricted: bool | None = None,
    terms: Sequence[str] = (),
    # 기본값은 serializers.py의 것과 같게 둔다. 층의 방향 때문에 그 값을 가져오지 못한다
    page: int = 1,
    page_size: int = 20,
    now: datetime,
) -> StationPage:
    """거른 충전소의 한 페이지. 이름(한국어 정렬 규칙), 그다음 stat_id 순서다.

    이름이 없는 충전소는 맨 뒤다. 충전기(삭제 표시 아님)가 하나도 없는 충전소는 필터와 상관없이
    나오지 않는다: 열어도 보여 줄 것이 없다 (design.md 9장 "찾기에 더한 것").

    terms는 검색어의 낱말이다. 낱말마다 이름이나 주소에 들어 있어야 하고 (대소문자를 가리지
    않는다) 모든 낱말이 그래야 한다. 낱말이 있으면 모든 낱말이 이름에 들어 있는 충전소가 먼저
    나오고, 그 안에서와 나머지에서는 위의 순서다.

    speed를 주면 today, today_levels, summary는 그 종류의 충전기만의 것이다
    (종류별 집계에서 읽는다).
    charger_count, abnormal_count, out_of_service는 걸러도 충전소 전체의 값이다.

    쿼리는 여섯 번이다: 수 세기, 충전소 한 페이지, 그 충전소들의 충전기, 그 충전소들의 충전기 상태,
    집계 기간, 그 충전소들의 오늘 요일 집계 행. 충전기가 모두 비정상인 충전소가 그 페이지에 있으면
    그 충전소들의 찬 시간을 더하는 한 번이 더 든다. 집계 기간이 없으면 집계 행도 찬 시간도 읽지
    않는다. 줄이 없는 페이지(끝을 넘었거나 거른 결과가 없다)는 수 세기와 집계 기간, 두 번이다.
    충전소마다 묻지 않는다.
    값의 검사(page와 page_size의 범위, NUL 문자)는 부르는 쪽이 한다. now는 오늘 요일을 정한다.
    """
    slot = occupancy.current_slot(now)
    matched = Station.objects.all()
    # 빈 목록은 거르지 않는다는 뜻이다. 한 목록 안의 값들은 "또는"이고 조건끼리는 "그리고"다
    if zscodes:
        matched = matched.filter(zscode__in=zscodes)
    if kinds:
        matched = matched.filter(kind__in=kinds)
    if restricted is True:
        matched = matched.filter(limit_yn="Y")
    elif restricted is False:
        # 제한 여부를 모르는 충전소(NULL)는 제한이 없는 쪽에 둔다
        matched = matched.exclude(limit_yn="Y")
    for term in terms:
        matched = matched.filter(Q(stat_nm__icontains=term) | Q(addr__icontains=term))
    # 충전기(삭제 표시 아님)가 하나라도 있는 충전소. speed를 주면 그 종류의 충전기로 좁힌다.
    # 조인하지 않는다: 충전소가 충전기 수만큼 불어난다
    alive = _alive_chargers()
    if speed is not None:
        alive = alive.filter(speed=speed)

    matched = matched.filter(Exists(alive))

    order = [Collate(F("stat_nm"), NAME_COLLATION).asc(nulls_last=True), F("stat_id").asc()]
    if terms:
        # 모든 낱말이 이름에 들어 있는 충전소가 먼저다. 주소로만 맞은 곳이 이름으로 맞은 곳을
        # 묻지 않게 한다
        in_name = Q()
        for term in terms:
            in_name &= Q(stat_nm__icontains=term)
        order.insert(0, Case(When(in_name, then=0), default=1).asc())

    count = matched.count()
    offset = (page - 1) * page_size
    # 끝을 넘은 페이지는 읽지 않는다. 아주 큰 page가 DB의 정수 범위를 넘는 OFFSET이 되는 것도 막는다
    stations = list(matched.order_by(*order)[offset : offset + page_size]) if offset < count else []
    period = AggPeriod.objects.first()

    stat_ids = [station.stat_id for station in stations]
    counts: dict[str, dict[str | None, int]] = defaultdict(dict)
    alive_ids: dict[str, set[str]] = defaultdict(set)
    abnormal: dict[str, int] = {}
    occupied: dict[str, int] = {}
    rows: dict[str, list[occupancy.Measures]] = defaultdict(list)
    if stat_ids:
        # 삭제 표시인 충전기는 세지 않는다 (상세와 같다). DB에서 묶어 세지 않고 키를 읽는다:
        # 어느 상태가 이 충전기들의 것인지 맞춰야 한다
        charger_keys = (
            Charger.objects.filter(station_id__in=stat_ids)
            .exclude(del_yn="Y")
            .values_list("station_id", "charger_id", "speed")
        )
        for stat_id, charger_id, charger_speed in charger_keys:
            counts[stat_id][charger_speed] = counts[stat_id].get(charger_speed, 0) + 1
            alive_ids[stat_id].add(charger_id)
        # charger_state에는 마트에 없는 충전기도 있다. 위에서 읽은 충전기의 것만 센다
        states = ChargerState.objects.filter(stat_id__in=stat_ids).values_list(
            "stat_id", "charger_id", "status_code"
        )
        status_codes: dict[str, list[str | None]] = defaultdict(list)
        for stat_id, charger_id, status_code in states:
            if charger_id in alive_ids.get(stat_id, ()):
                status_codes[stat_id].append(status_code)
        abnormal = {stat_id: _abnormal_count(found) for stat_id, found in status_codes.items()}
        if period is not None:
            # speed로 거른 목록의 띠는 그 종류의 것이다: 급속을 찾는 사람에게 완속이 섞인 패턴은
            # 틀린 답이다 (design.md 6장 "속도별 충전소 집계")
            today_rows: QuerySet[AggStationHourly] | QuerySet[AggStationSpeedHourly]
            if speed is None:
                today_rows = AggStationHourly.objects.filter(station_id__in=stat_ids, dow=slot.dow)
            else:
                today_rows = AggStationSpeedHourly.objects.filter(
                    station_id__in=stat_ids, dow=slot.dow, speed=speed
                )
            for row in today_rows:
                rows[row.station_id].append(row)
            # 찬 시간은 충전기가 모두 비정상인 충전소에서만 쓰인다. 드문 경우라 그때만 읽는다
            all_abnormal = [
                stat_id for stat_id, found in abnormal.items() if found == len(alive_ids[stat_id])
            ]
            if all_abnormal:
                summed = (
                    AggStationHourly.objects.filter(station_id__in=all_abnormal)
                    .values_list("station_id")
                    .annotate(seconds=Sum("occupied_seconds"))
                    .order_by()
                )
                occupied = dict(summed)

    return StationPage(
        count=count,
        page=page,
        page_size=page_size,
        now=slot,
        period=period,
        stations=[
            _station_row(
                station,
                counts.get(station.stat_id, {}),
                rows.get(station.stat_id, []),
                period,
                slot=slot,
                speed=speed,
                abnormal_count=abnormal.get(station.stat_id, 0),
                occupied_seconds=occupied.get(station.stat_id, 0),
            )
            for station in stations
        ],
    )


def _station_row(
    station: Station,
    chargers_by_speed: Mapping[str | None, int],
    rows: Sequence[occupancy.Measures],
    period: AggPeriod | None,
    *,
    slot: occupancy.Slot,
    speed: Charger.Speed | None,
    abnormal_count: int,
    occupied_seconds: int,
) -> StationRow:
    """충전소 하나와 그 충전소의 값들을 목록의 한 줄로 엮는다. DB를 읽지 않는다.

    chargers_by_speed는 speed별 충전기 수다 (speed를 모르는 충전기는 None 아래에 있다).
    집계 기간이 없거나 이 충전소의 오늘 요일 집계 행이 없으면 today는 None이다.
    rows는 충전소 전체의 행이거나 한 종류의 행이다 (speed로 거른 목록). speed는 rows가 어느 쪽인지를
    말한다: 한마디의 "몇 대 중"이 그 종류의 충전기 수가 된다. slot은 지금 칸이다.
    occupied_seconds는 집계 기간 전체에서 찬 시간이다 (rows는 오늘 요일뿐이다). 충전기가 모두
    비정상일 때만 쓰이므로 그 밖의 충전소는 0을 줘도 된다.
    """
    charger_count = ChargerCount(
        total=sum(chargers_by_speed.values()),
        fast=chargers_by_speed.get(Charger.Speed.FAST, 0),
        slow=chargers_by_speed.get(Charger.Speed.SLOW, 0),
    )
    today = None
    if period is not None and rows:
        today = occupancy.day_strip(
            rows, dow=slot.dow, min_observable_weeks=period.min_observable_weeks
        )
    out_of_service = occupancy.is_out_of_service(
        charger_count=charger_count.total,
        abnormal_count=abnormal_count,
        occupied_seconds=occupied_seconds,
    )
    return StationRow(
        station=station,
        facility_label=codes.facility_label(station.kind),
        restricted=codes.yes_no(station.limit_yn),
        charger_count=charger_count,
        abnormal_count=abnormal_count,
        out_of_service=out_of_service,
        summary=sentences.summary(
            out_of_service=out_of_service,
            rate=None if today is None else today[slot.hour],
            charger_count=(
                charger_count.total if speed is None else chargers_by_speed.get(speed, 0)
            ),
        ),
        today=today,
        today_levels=None if today is None else occupancy.levels(today),
    )


def _alive_chargers() -> QuerySet[Charger]:
    """바깥 쿼리의 충전소에 딸린, 삭제 표시가 아닌 충전기. Exists에 넣어 쓴다.

    이것이 하나라도 있는 충전소가 "목록에 나오는 충전소"다. 목록과 필터의 선택지가 같은 것을 센다.
    """

    return Charger.objects.filter(station_id=OuterRef("pk")).exclude(del_yn="Y")


def districts() -> list[CodeCount]:
    """목록에 나오는 충전소가 있는 시군구와 그 충전소 수. 쿼리는 한 번이다.

    이름의 가나다순이고 이름이 없는 코드는 맨 뒤다 (design.md 9장 "찾기에 더한 것").
    """
    return _code_counts(_count_by("zscode"), codes.district_label)


def facilities() -> list[CodeCount]:
    """목록에 나오는 충전소가 있는 시설 유형과 그 충전소 수. 쿼리는 한 번이다.

    순서는 districts와 같다.
    """
    return _code_counts(_count_by("kind"), codes.facility_label)


def _count_by(column: Literal["zscode", "kind"]) -> list[tuple[str, int]]:
    """목록에 나오는 충전소를 column의 값으로 묶어 센다. 값이 없는 충전소는 세지 않는다.

    값이 없는 충전소는 그 필터로 고를 수 없다. 다른 필터를 걸었을 때의 수가 아니라 전체의 수다.
    """
    grouped = (
        Station.objects.filter(Exists(_alive_chargers()), **{f"{column}__isnull": False})
        .values_list(column)
        .annotate(stations=Count("stat_id"))
        .order_by()
    )

    return list(grouped)


def _code_counts(
    counted: Iterable[tuple[str, int]], label_of: Callable[[str], str | None]
) -> list[CodeCount]:
    """코드와 수의 쌍에 이름을 붙이고 줄을 세운다. DB를 읽지 않는다.

    이름은 backend의 코드표에서 온 한글이라 파이썬의 글자 순서가 가나다순이다 (DB의 정렬 규칙이
    필요한 것은 받은 그대로의 충전소 이름이다). 이름이 없는 코드는 맨 뒤에 code순으로 둔다.
    """
    items = [
        CodeCount(code=code, label=label_of(code), station_count=stations)
        for code, stations in counted
    ]
    return sorted(items, key=lambda item: (item.label is None, item.label or "", item.code))
