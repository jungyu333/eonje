/**
 * 붐비는 정도의 다섯 단계를 칠하는 클래스 (web-design.md 7장 "데이터 그림의 규칙"). 하루 띠와 히트맵이 함께 쓴다.
 * 단계는 API가 준 것(1~5)이고 웹은 비율을 읽어 다시 정하지 않는다.
 */

/** 단계마다의 바탕. 클래스의 이름을 통째로 적어야 Tailwind가 만든다 (이어 붙인 이름은 찾지 못한다). */
const LEVEL_CLASS: Record<number, string> = {
  1: "bg-ramp-1",
  2: "bg-ramp-2",
  3: "bg-ramp-3",
  4: "bg-ramp-4",
  5: "bg-ramp-5",
};

/** 자료가 모자란 칸: 빗금이다. 빈 칸으로 두면 "비어 있음"으로 읽힌다. */
export const HATCH_CLASS = "bg-hatch";

export const LEVELS = [1, 2, 3, 4, 5] as const;

/** 그 단계의 바탕. 단계가 없거나 모르는 단계(backend가 웹보다 새 버전이다)는 빗금이다: 틀린 짙기를 칠하지 않는다. */
export function levelClass(level: number | null): string {
  return (level === null ? undefined : LEVEL_CLASS[level]) ?? HATCH_CLASS;
}
