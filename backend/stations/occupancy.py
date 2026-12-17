"""점유 패턴의 계산. 마트의 집계 행을 응답의 칸으로 바꾼다. DB를 읽지 않는다.

마트는 점유된 시간과 볼 수 있었던 시간을 따로 저장하고 "부족" 기준값은 agg_period에 적어 둔다.
점유율과 "부족" 판정은 여기서 한다 (design.md 6장, 9장 "조회 API의 규칙").
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from zoneinfo import ZoneInfo

# 요일과 시간은 KST로 센다. 마트의 dow·hour가 KST다 (design.md 6장)
KST = ZoneInfo("Asia/Seoul")

DAYS = range(1, 8)
HOURS = range(24)

_RATE_DIGITS = 4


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

    insufficient이면 rate는 None이다: 믿을 수 없는 값은 내보내지 않는다 (FR-11).
    session_count는 그 시간에 시작한 세션의 수다. 점유된 시간이 있어도 0일 수 있다.
    """

    dow: int
    hour: int
    rate: float | None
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
        insufficient=True,
        observable_weeks=0,
        session_count=0,
        avg_session_seconds=None,
    )
