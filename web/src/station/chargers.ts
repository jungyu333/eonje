/**
 * 충전기 구역의 줄 (web-design.md 7장 "충전기"): 종류와 출력마다 한 줄이다 ("완속 7kW 8대").
 * 충전기의 지금 상태는 보여 주지 않는다. 고장으로 보이는 것의 수만 센다 (`status.group`이 `abnormal`).
 */
import type { components } from "@/api/schema";

type Charger = components["schemas"]["Charger"];

export interface ChargerGroup {
  speed: "fast" | "slow" | null;
  outputKw: number | null;
  count: number;
  /** 그 가운데 고장으로 보이는 것. */
  abnormal: number;
}

const SPEED_ORDER = { fast: 0, slow: 1, unknown: 2 };

/**
 * 충전기를 종류와 출력으로 묶는다. 순서는 급속, 완속, 종류를 모르는 것이고 그 안에서는 출력이 큰 것부터다.
 * 출력을 모르는 것은 그 종류의 맨 뒤다.
 */
export function chargerGroups(chargers: readonly Charger[]): ChargerGroup[] {
  const groups = new Map<string, ChargerGroup>();
  for (const charger of chargers) {
    const key = `${charger.speed ?? ""}|${charger.output_kw ?? ""}`;
    const group = groups.get(key) ?? {
      speed: charger.speed,
      outputKw: charger.output_kw,
      count: 0,
      abnormal: 0,
    };
    group.count += 1;
    if (charger.status?.group === "abnormal") {
      group.abnormal += 1;
    }
    groups.set(key, group);
  }
  return [...groups.values()].sort(
    (a, b) =>
      SPEED_ORDER[a.speed ?? "unknown"] - SPEED_ORDER[b.speed ?? "unknown"] ||
      (b.outputKw ?? -1) - (a.outputKw ?? -1),
  );
}

/** 충전기의 줄에 적는 조각: 종류("급속", "완속", 모르면 "충전기"), 출력("7kW", 모르면 `null`), 대수("8대"). */
export function groupParts(group: ChargerGroup): {
  kind: string;
  output: string | null;
  count: string;
} {
  return {
    kind: group.speed === "fast" ? "급속" : group.speed === "slow" ? "완속" : "충전기",
    output: group.outputKw === null ? null : `${kw(group.outputKw)}kW`,
    count: `${group.count}대`,
  };
}

/** 머리의 출력: "7kW", "50~200kW". 둘 다 모르면 `null`이다. */
export function outputLabel(range: { min: number | null; max: number | null }): string | null {
  const min = range.min ?? range.max;
  const max = range.max ?? range.min;
  if (min === null || max === null) {
    return null;
  }
  // 적는 글자가 같으면 하나만 적는다: 7과 7.04는 둘 다 "7"이다
  return kw(min) === kw(max) ? `${kw(min)}kW` : `${kw(min)}~${kw(max)}kW`;
}

/** 소수는 한 자리까지만 적는다: 7, 3.5, 100. */
function kw(value: number): string {
  return String(Math.round(value * 10) / 10);
}

/**
 * "급속 2대, 완속 8대". 속도를 모르는 충전기는 `total`에만 들어 있다: 섞여 있으면 "그 밖 3대"로 적어
 * 대수가 줄어 보이지 않게 하고, 그것뿐이면 전체 대수만 말한다.
 */
export function countLabel(count: components["schemas"]["ChargerCount"]): string {
  const known = [
    count.fast > 0 ? `급속 ${count.fast}대` : "",
    count.slow > 0 ? `완속 ${count.slow}대` : "",
  ].filter(Boolean);
  if (known.length === 0) {
    return `충전기 ${count.total}대`;
  }
  const rest = count.total - count.fast - count.slow;
  return [...known, rest > 0 ? `그 밖 ${rest}대` : ""].filter(Boolean).join(", ");
}
