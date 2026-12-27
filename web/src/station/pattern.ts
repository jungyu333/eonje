/**
 * 상세 화면이 패턴을 고르고 칸을 옮기는 함수 (design.md 9장 "상세 화면").
 *
 * 계산은 API가 한다: 단계, 문장, 빈 자리의 수는 받은 그대로 쓴다. 여기 있는 것은 받은 것 가운데
 * 무엇을 보여 줄지 고르는 일(속도, 오늘이 평일인지 주말인지, 고른 칸)과 칸의 이름을 적는 일이다.
 * 화면도 API를 부르는 자리도 모른다.
 */
import type { components } from "@/api/schema";

type Detail = components["schemas"]["StationDetail"];
type Conclusion = components["schemas"]["Conclusion"];
type Sentence = components["schemas"]["Sentence"];
type DaySentence = components["schemas"]["DaySentence"];
type Occupancy = components["schemas"]["Occupancy"];
export type Cell = components["schemas"]["Cell"];
export type Slot = components["schemas"]["Slot"];

/** 볼 종류. `all`은 주소에 적지 않는다. */
export type Speed = "all" | "fast" | "slow";

export const SPEEDS = ["all", "fast", "slow"] as const;

export const SPEED_NAME: Record<Speed, string> = { all: "전체", fast: "급속", slow: "완속" };

/** 요일의 이름. `dow`는 1=월 ... 7=일이다. */
const DOW_NAMES = ["월요일", "화요일", "수요일", "목요일", "금요일", "토요일", "일요일"];

const DAYS = 7;
const HOURS = 24;

/**
 * 전체, 급속, 완속을 고르게 할 것인가. 급속과 완속이 함께 있고 둘 다 패턴이 있는 충전소에서만이다.
 * 죽은 충전소는 고르게 하지 않는다: 어느 종류로 봐도 보여 줄 패턴이 없다 (web-design.md 7장 "결론 문장").
 */
export function hasSpeedSwitch(detail: Detail): boolean {
  return !detail.out_of_service && detail.by_speed.fast !== null && detail.by_speed.slow !== null;
}

/**
 * 주소의 `speed`에서 볼 종류를 읽는다. 찾기와 이름이 같다 (`?speed=fast`).
 * 고를 수 없는 충전소이거나 모르는 값이면 전체다: 이 값은 API로 가지 않아 틀렸다고 알려 줄 곳이 없다.
 */
export function readSpeed(raw: string | string[] | undefined, detail: Detail): Speed {
  const value = (Array.isArray(raw) ? raw[raw.length - 1] : raw)?.trim();
  if (hasSpeedSwitch(detail) && (value === "fast" || value === "slow")) {
    return value;
  }
  return "all";
}

/** 상세의 주소. 전체는 쿼리가 없다. */
export function stationHref(id: string, speed: Speed = "all"): string {
  const path = `/stations/${encodeURIComponent(id)}`;
  return speed === "all" ? path : `${path}?speed=${speed}`;
}

/** 고른 종류로 보여 줄 것. 대수, 출력, 결론, 요일별 글, 히트맵이 함께 바뀐다 (web-design.md 4장). */
export interface PatternView {
  speed: Speed;
  chargerCount: number;
  outputKw: { min: number | null; max: number | null };
  conclusion: Conclusion;
  days: DaySentence[] | null;
  occupancy: Occupancy | null;
}

/**
 * 그 종류의 패턴. 그 종류의 패턴이 없으면 전체의 것이다.
 *
 * 죽은 충전소(`out_of_service`)는 결론만 남기고 요일별 글과 히트맵을 비운다 (design.md 9장 "패턴에 더한 것"):
 * 찬 적이 없어 요일마다 "거의 늘 여유 있어요"이고 칸이 모두 1단계로 와서, 그대로 그리면 결론과 반대로 읽힌다.
 */
export function patternOf(detail: Detail, speed: Speed): PatternView {
  const view = pick(detail, speed);
  return detail.out_of_service ? { ...view, days: null, occupancy: null } : view;
}

function pick(detail: Detail, speed: Speed): PatternView {
  const pattern = speed === "all" ? null : detail.by_speed[speed];
  if (speed === "all" || pattern === null) {
    return {
      speed: "all",
      chargerCount: detail.charger_count.total,
      outputKw: detail.output_kw,
      conclusion: detail.conclusion,
      days: detail.days,
      occupancy: detail.occupancy,
    };
  }
  // 그 종류의 출력은 응답에 따로 없다. 충전기의 목록에서 가장 작은 것과 큰 것을 고른다
  const outputs = detail.chargers
    .filter((charger) => charger.speed === speed && charger.output_kw !== null)
    .map((charger) => charger.output_kw as number);
  return {
    speed,
    chargerCount: pattern.charger_count,
    outputKw: {
      min: outputs.length > 0 ? Math.min(...outputs) : null,
      max: outputs.length > 0 ? Math.max(...outputs) : null,
    },
    conclusion: pattern.conclusion,
    days: pattern.days,
    occupancy: pattern.occupancy,
  };
}

/**
 * 오늘 쪽의 결론 문장. 평일과 주말이 같으면 `all`만 오고, 다르면 `weekday`와 `weekend`만 온다
 * (web-design.md 7장). 오늘이 토요일이나 일요일이면 주말의 것이다. 오늘은 응답의 `now.dow`다.
 */
export function conclusionFor(conclusion: Conclusion, dow: number): Sentence | null {
  if (conclusion.all !== null) {
    return conclusion.all;
  }
  const [today, other] =
    dow >= 6 ? [conclusion.weekend, conclusion.weekday] : [conclusion.weekday, conclusion.weekend];
  return today ?? other;
}

/** 그 요일과 시간의 칸. 응답에 없으면 `undefined`다. */
export function cellAt(cells: readonly Cell[], slot: Slot): Cell | undefined {
  return cells.find((cell) => cell.dow === slot.dow && cell.hour === slot.hour);
}

export function sameSlot(a: Slot, b: Slot): boolean {
  return a.dow === b.dow && a.hour === b.hour;
}

/**
 * 몇 시간 옮긴 칸 (이전과 다음). 자정을 넘으면 요일이 바뀌고, 일요일 밤의 다음은 월요일 0시다.
 */
export function moveSlot(slot: Slot, hours: number): Slot {
  const total = DAYS * HOURS;
  const index = ((((slot.dow - 1) * HOURS + slot.hour + hours) % total) + total) % total;
  return { dow: Math.floor(index / HOURS) + 1, hour: index % HOURS };
}

/**
 * 화살표 키로 옮긴 칸 (web-design.md 4장 "시안"). 좌우는 시간이고 `moveSlot`과 같다.
 * 위아래는 요일이고 시간은 그대로다: 월요일의 위는 일요일이다. 다른 키면 `null`이다.
 */
export function moveByKey(slot: Slot, key: string): Slot | null {
  switch (key) {
    case "ArrowLeft":
      return moveSlot(slot, -1);
    case "ArrowRight":
      return moveSlot(slot, 1);
    case "ArrowUp":
      return { dow: ((slot.dow + DAYS - 2) % DAYS) + 1, hour: slot.hour };
    case "ArrowDown":
      return { dow: (slot.dow % DAYS) + 1, hour: slot.hour };
    default:
      return null;
  }
}

export function dowName(dow: number): string {
  return DOW_NAMES[dow - 1] ?? "";
}

/**
 * 시각을 가리키는 말: "자정", "아침 8시", "낮 12시", "밤 10시" (web-design.md 7장 "시각을 가리키는 말").
 * backend의 문장(`stations/sentences.py`)과 같은 규칙이다: 결론이 "저녁 6시"라고 한 칸을 눌렀을 때
 * 칸의 이름도 "저녁 6시"여야 한다. 규칙을 바꾸면 두 곳을 함께 고친다.
 */
export function hourName(hour: number): string {
  if (hour === 0) {
    return "자정";
  }
  if (hour === 12) {
    return "낮 12시";
  }
  const part =
    hour < 6 ? "새벽" : hour < 11 ? "아침" : hour < 17 ? "낮" : hour < 21 ? "저녁" : "밤";
  return `${part} ${hour % 12}시`;
}

/** 칸의 이름: "수요일 저녁 6시". */
export function slotName(slot: Slot): string {
  return `${dowName(slot.dow)} ${hourName(slot.hour)}`;
}

const MINUTE = 60;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

/**
 * 머문 시간의 한 줄: "한번 자리가 차면 보통 15시간쯤 뒤에 비어요" (web-design.md 4장 "시안").
 * 한 시간이 안 되면 10분 단위("40분쯤"), 이틀이 안 되면 시간, 그 위는 날이다. 값이 없으면 `null`이다.
 */
export function stayText(seconds: number | null): string | null {
  if (seconds === null || seconds <= 0) {
    return null;
  }
  let span: string;
  if (seconds < HOUR - 5 * MINUTE) {
    span = `${Math.max(1, Math.round(seconds / (10 * MINUTE))) * 10}분`;
  } else if (seconds < 2 * DAY) {
    span = `${Math.round(seconds / HOUR)}시간`;
  } else {
    span = `${Math.round(seconds / DAY)}일`;
  }
  return `한번 자리가 차면 보통 ${span}쯤 뒤에 비어요`;
}

/** 히트맵의 칸 하나에서 화면이 쓰는 것. 브라우저로 넘기므로 필요한 것만 남긴다. */
export interface HeatCell {
  /** 단계(1~5). 자료가 모자라면 `null`이다. */
  level: number | null;
  /** 빈 자리의 문장. 자료가 모자라면 `null`이다. */
  text: string | null;
}

/** 칸이 `heatCells`의 몇 번째인가: 월요일 0시가 0이고 일요일 23시가 167이다. */
export function slotIndex(slot: Slot): number {
  return (slot.dow - 1) * HOURS + slot.hour;
}

/**
 * 히트맵에 그릴 168칸. 순서는 월요일 0시부터 일요일 23시까지다 (`slotIndex`).
 * 응답에 없는 칸은 자료가 모자란 칸과 같게 둔다: 빗금이다.
 */
export function heatCells(cells: readonly Cell[]): HeatCell[] {
  const grid: HeatCell[] = Array.from({ length: DAYS * HOURS }, () => ({
    level: null,
    text: null,
  }));
  for (const cell of cells) {
    if (cell.dow >= 1 && cell.dow <= DAYS && cell.hour >= 0 && cell.hour < HOURS) {
      grid[slotIndex(cell)] = { level: cell.level, text: cell.free_text };
    }
  }
  return grid;
}

/** 범례에 적는 기간: "11월 29일 ~ 12월 26일". 날짜는 `2026-11-29` 모양으로 온다. */
export function periodLabel(period: { start: string; end: string }): string {
  const day = (iso: string) => {
    const [, month, date] = iso.split("-").map(Number);
    return `${month}월 ${date}일`;
  };
  return `${day(period.start)} ~ ${day(period.end)}`;
}
