"""점유 패턴의 계산. 마트의 집계 행을 응답의 칸으로 바꾼다. DB를 읽지 않는다.

마트는 점유된 시간과 볼 수 있었던 시간을 따로 저장하고 "부족" 기준값은 agg_period에 적어 둔다.
점유율과 "부족" 판정은 여기서 한다 (design.md 6장, 9장 "조회 API의 규칙").
"""

from bisect import bisect_right
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from zoneinfo import ZoneInfo

# 요일과 시간은 KST로 센다. 마트의 dow·hour가 KST다 (design.md 6장)
KST = ZoneInfo("Asia/Seoul")

DAYS = range(1, 8)
HOURS = range(24)
# 평일과 주말. 공휴일은 가리지 않는다: 집계가 요일로만 나뉜다 (design.md 9장 "패턴에 더한 것")
WEEKDAYS = range(1, 6)
WEEKEND = range(6, 8)

_RATE_DIGITS = 4

# 단계를 가르는 점유율. 넷이 다섯 단계를 만든다: 10% 미만이 1이고 80% 이상이 5다.
# 설정이 아니라 설계다. 바꾸면 화면의 색이 뜻하는 것이 바뀐다
# (web-design.md 7장 "데이터 그림의 규칙")
LEVEL_BOUNDS = (0.1, 0.3, 0.6, 0.8)


class Measures(Protocol):
    """집계 테이블의 한 행에서 읽는 값. 충전소 집계와 충전기 집계의 모델이 둘 다 맞는다."""

    @property
    def dow(self) -> int: ...

    @property
    def hour(self) -> int: ...

    @property
    def occupied_seconds(self) -> int: ...

    @property
    def observable_seconds(self) -> int: ...

    @property
    def observable_weeks(self) -> int: ...

    @property
    def session_count(self) -> int: ...

    @property
    def avg_session_seconds(self) -> int | None: ...


@dataclass(frozen=True, slots=True)
class Slot:
    """요일×시간 칸의 자리. dow는 1=월 ... 7=일, hour는 0~23 (KST)."""

    dow: int
    hour: int


@dataclass(frozen=True, slots=True)
class Cell:
    """응답의 칸 하나.

    insufficient이면 rate와 level은 None이다: 믿을 수 없는 값은 내보내지 않는다 (FR-11).
    session_count는 그 시간에 시작한 세션의 수다. 점유된 시간이 있어도 0일 수 있다.
    """

    dow: int
    hour: int
    rate: float | None
    level: int | None
    insufficient: bool
    observable_weeks: int
    session_count: int
    avg_session_seconds: int | None


@dataclass(frozen=True, slots=True)
class SessionSummary:
    """칸을 합친 세션의 수와 평균 길이. 세션이 없으면 평균은 None."""

    session_count: int
    avg_session_seconds: int | None


def current_slot(now: datetime) -> Slot:
    """그 시각이 속한 칸 (KST). 시간대가 없는 시각은 받지 않는다."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    local = now.astimezone(KST)
    return Slot(dow=local.isoweekday(), hour=local.hour)


def level(rate: float | None) -> int | None:
    """점유율이 속한 단계 1~5. 기준값과 같은 점유율은 위 단계다. None은 None이다.

    응답에 나가는 반올림한 점유율로 가른다: 받은 쪽이 rate로 다시 갈라도 같은 단계가 나온다.
    """
    if rate is None:
        return None
    return bisect_right(LEVEL_BOUNDS, rate) + 1


def levels(rates: Iterable[float | None]) -> list[int | None]:
    """점유율들의 단계. 순서와 개수가 받은 것과 같다. 하루 띠의 단계다."""
    return [level(rate) for rate in rates]


def to_cell(row: Measures, *, min_observable_weeks: int) -> Cell:
    """집계 행 하나를 칸으로 바꾼다.

    볼 수 있었던 주가 기준보다 적으면 "부족"이다. 볼 수 있었던 시간이 0인 행도 나눌 수 없으므로
    "부족"으로 본다 (기준을 넘는 주가 있으면 생기지 않는 경우다).
    """
    insufficient = row.observable_weeks < min_observable_weeks or row.observable_seconds <= 0
    rate = (
        None if insufficient else round(row.occupied_seconds / row.observable_seconds, _RATE_DIGITS)
    )
    return Cell(
        dow=row.dow,
        hour=row.hour,
        rate=rate,
        level=level(rate),
        insufficient=insufficient,
        observable_weeks=row.observable_weeks,
        session_count=row.session_count,
        avg_session_seconds=row.avg_session_seconds if row.session_count > 0 else None,
    )


def grid(rows: Iterable[Measures], *, min_observable_weeks: int) -> list[Cell]:
    """집계 행들을 168칸으로 만든다. 요일, 시간 순서다.

    행이 없는 칸은 본 적이 없는 칸이다: "부족"이고 값은 전부 0이다. 집계 잡은 충전소마다
    168행을 쓰므로 평소에는 생기지 않는다.
    """
    by_slot = {(row.dow, row.hour): row for row in rows}
    cells: list[Cell] = []
    for dow in DAYS:
        for hour in HOURS:
            row = by_slot.get((dow, hour))
            if row is None:
                cells.append(_unseen(dow, hour))
            else:
                cells.append(to_cell(row, min_observable_weeks=min_observable_weeks))
    return cells


def day_strip(
    rows: Iterable[Measures], *, dow: int, min_observable_weeks: int
) -> list[float | None]:
    """한 요일의 집계 행들을 0시~23시의 점유율 24개로 만든다. 목록의 하루 띠다.

    값과 "부족" 판정은 to_cell과 같다. "부족"인 시간과 행이 없는 시간은 None이다: 띠는 칸을
    그리거나 비워 둘 뿐이라 둘을 구분하지 않는다. 다른 요일의 행은 쓰지 않는다.
    """
    by_hour = {row.hour: row for row in rows if row.dow == dow}
    strip: list[float | None] = []
    for hour in HOURS:
        row = by_hour.get(hour)
        if row is None:
            strip.append(None)
        else:
            strip.append(to_cell(row, min_observable_weeks=min_observable_weeks).rate)

    return strip


def profile(
    rows: Iterable[Measures], *, days: Collection[int], min_observable_weeks: int
) -> list[float | None]:
    """요일 묶음의 시간별 점유율 24개 (0시~23시). 결론 문장이 읽는 값이다.

    그 시간의 묶음에 든 칸들의 점유된 초의 합 ÷ 볼 수 있었던 초의 합이다. 점유율의 평균이 아니다:
    충전소의 값과 정의가 같다. "부족"인 칸은 더하지 않고 (판정은 to_cell과 같다), 더할 칸이 없는
    시간은 None이다.
    """
    occupied = [0] * len(HOURS)
    observable = [0] * len(HOURS)
    for row in rows:
        if row.dow not in days:
            continue
        if row.observable_weeks < min_observable_weeks or row.observable_seconds <= 0:
            continue
        occupied[row.hour] += row.occupied_seconds
        observable[row.hour] += row.observable_seconds
    return [
        round(occupied[hour] / observable[hour], _RATE_DIGITS) if observable[hour] > 0 else None
        for hour in HOURS
    ]


def is_out_of_service(*, charger_count: int, abnormal_count: int, occupied_seconds: int) -> bool:
    """죽은 충전소인가: 충전기가 모두 비정상이고 집계 기간 안에 찬 시간이 없다.

    모두 비정상이어도 기간 안에 쓰인 곳은 아니다: 패턴을 그대로 보여 준다. 집계가 없는 곳은
    찬 시간이 0이다. 충전기가 없는 충전소는 죽은 것이 아니라 보여 줄 것이 없는 것이다
    (design.md 9장 "패턴에 더한 것").
    """
    return charger_count > 0 and abnormal_count == charger_count and occupied_seconds == 0


def summarize_sessions(cells: Sequence[Cell]) -> SessionSummary:
    """칸의 세션 수를 더하고, 칸의 평균 길이를 세션 수로 가중해 평균한다.

    칸의 평균이 초 단위로 반올림된 값이라 결과에도 그만큼의 오차가 있다. "부족"인 칸의
    세션도 센다: 세션은 실제로 있었다.
    """
    counted = [(c.session_count, c.avg_session_seconds) for c in cells if c.session_count > 0]
    total = sum(count for count, _ in counted)
    weighted = [(count, avg) for count, avg in counted if avg is not None]
    weight = sum(count for count, _ in weighted)
    if weight == 0:
        return SessionSummary(session_count=total, avg_session_seconds=None)
    seconds = sum(count * avg for count, avg in weighted)
    return SessionSummary(session_count=total, avg_session_seconds=round(seconds / weight))


def _unseen(dow: int, hour: int) -> Cell:
    return Cell(
        dow=dow,
        hour=hour,
        rate=None,
        level=None,
        insufficient=True,
        observable_weeks=0,
        session_count=0,
        avg_session_seconds=None,
    )
