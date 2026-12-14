"""집계 기간과 그 안에서 '볼 수 있었던 시간' 고르기. 순수 함수 (design.md 6장 "집계 규칙").

상태 변경분 run 하나는 그 직전 몇 분(API 창, status_period_min) 동안 바뀐 충전기를 알려 준다.
그래서 완료된 run의 [collected_at - 창, collected_at)을 '본 시간'으로 친다. run이 빠진 시간은
'모름'이고 점유율의 분자에도 분모에도 들어가지 않는다.

collected_at은 수집을 실제로 한 시각이 아니라 예정 시각(run_after)이다. 실제 호출은 그보다
조금 늦으므로 본 시간도 그만큼 뒤로 밀려 있다. 수집의 지연 허용치 안이라 감수한다.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from eonje.storage.raw.paths import Dataset
from eonje.storage.raw.run import RunManifest
from eonje.timeutil import KST, require_aware


@dataclass(frozen=True)
class AggWindow:
    """집계 기간. 날짜는 KST이고 end_date도 기간에 들어간다."""

    start_date: date
    end_date: date
    weeks: int

    @property
    def start(self) -> datetime:
        """기간이 시작하는 시각 (start_date의 KST 0시)."""
        return datetime.combine(self.start_date, time.min, tzinfo=KST)

    @property
    def end(self) -> datetime:
        """기간이 끝나는 시각 (end_date 다음 날의 KST 0시). 이 시각은 기간에 들어가지 않는다."""
        return datetime.combine(self.end_date + timedelta(days=1), time.min, tzinfo=KST)


@dataclass(frozen=True)
class Interval:
    """본 시간 한 토막. start는 들어가고 end는 들어가지 않는다. 둘 다 UTC다."""

    start: datetime
    end: datetime

    @property
    def seconds(self) -> int:
        return int((self.end - self.start).total_seconds())


def agg_window(run_after: datetime, *, weeks: int) -> AggWindow:
    """run_after의 KST 날짜 전날로 끝나는 weeks × 7일.

    오늘은 넣지 않는다 (하루가 다 지나지 않았다). 요일마다 정확히 weeks번 들어간다.
    """
    require_aware("run_after", run_after)
    if weeks < 1:
        raise ValueError(f"weeks must be >= 1, got {weeks}")
    end_date = run_after.astimezone(KST).date() - timedelta(days=1)
    return AggWindow(end_date - timedelta(days=weeks * 7 - 1), end_date, weeks)


def observed_intervals(
    manifests: Iterable[RunManifest], *, window: AggWindow, period: timedelta
) -> list[Interval]:
    """기간 안에서 본 시간을 겹치지 않는 토막으로, 이른 것부터 돌려준다.

    - run 하나가 본 시간은 [collected_at - period, collected_at)이다
    - 잘린 run(예산 상한)은 일부 충전기를 놓쳤으므로 본 것으로 치지 않는다
    - 기간 밖은 잘라 낸다. 겹치거나 맞닿은 토막은 하나로 합친다
    상태 변경분 run의 manifest만 받는다. 마스터는 한 시점의 값이라 길이가 없다: 섞여 들어오면
    변경분이 빠진 시간까지 본 것으로 치게 되므로 ValueError를 낸다 (잘린 run이어도 낸다).
    """
    if period <= timedelta(0):
        raise ValueError(f"period must be positive, got {period}")
    runs = list(manifests)
    for m in runs:
        if m.dataset != Dataset.CHARGER_STATUS:
            raise ValueError(
                f"observed time comes from {Dataset.CHARGER_STATUS} runs only, "
                f"got {m.dataset} run {m.run_key}"
            )
    spans = sorted(
        (max(m.collected - period, window.start), min(m.collected, window.end))
        for m in runs
        if not m.truncated
    )
    merged: list[Interval] = []
    for start, end in spans:
        if start >= end:
            continue
        if merged and start <= merged[-1].end:
            if end > merged[-1].end:
                merged[-1] = Interval(merged[-1].start, end.astimezone(UTC))
        else:
            merged.append(Interval(start.astimezone(UTC), end.astimezone(UTC)))
    return merged


@dataclass(frozen=True)
class HourCell:
    """기간 안의 한 시간.

    dow는 1=월 ... 7=일, hour는 KST 0~23, week는 기간의 첫날부터 7일씩 센 0, 1, ...
    """

    start: datetime  # UTC
    dow: int
    hour: int
    week: int
    observed_seconds: int


def hour_cells(intervals: Iterable[Interval], *, window: AggWindow) -> list[HourCell]:
    """기간의 모든 한 시간과 그 안에서 본 초. 이른 것부터, weeks × 7 × 24개다.

    한 번도 보지 못한 시간도 0으로 들어 있다. 집계가 충전기마다 168칸을 모두 내려면 필요하다.
    한 주(7일 묶음)에는 요일×시간 칸이 한 번씩 들어 있다.
    """
    seen = sorted(intervals, key=lambda i: i.start)
    cells: list[HourCell] = []
    hour = timedelta(hours=1)
    at = window.start
    while at < window.end:
        until = at + hour
        seconds = sum(
            int((min(i.end, until) - max(i.start, at)).total_seconds())
            for i in seen
            if i.start < until and i.end > at
        )
        cells.append(
            HourCell(
                start=at.astimezone(UTC),
                dow=at.isoweekday(),
                hour=at.hour,
                week=(at.date() - window.start_date).days // 7,
                observed_seconds=seconds,
            )
        )
        at = until
    return cells
