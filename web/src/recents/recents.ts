/**
 * 최근 본 충전소의 목록을 다루는 함수 (web-design.md 4장 "흐름"). React도 브라우저도 모른다:
 * 저장된 글자를 읽고, 목록을 고쳐 돌려준다. 읽고 쓰는 일은 `store.ts`가 한다.
 */

/** 한 곳. 브라우저에 있는 것은 이것뿐이다: 한마디와 하루 띠는 없다. */
export interface Recent {
  id: string;
  name: string | null;
  address: string | null;
}

/** 두는 수. 넘치면 오래된 것부터 버린다. */
export const RECENTS_MAX = 20;

/** 찾기의 첫 화면에 보이는 수. */
export const RECENTS_ON_HOME = 5;

/**
 * 저장된 글자를 목록으로 읽는다. 없거나 깨졌으면 빈 목록이다: 남이 쓴 글자일 수 있으므로
 * (다른 버전의 웹, 사용자가 고친 값) 모양이 맞는 것만 받는다.
 */
export function parseRecents(raw: string | null): Recent[] {
  if (raw === null) {
    return [];
  }
  let value: unknown;
  try {
    value = JSON.parse(raw);
  } catch {
    return [];
  }
  if (!Array.isArray(value)) {
    return [];
  }
  const list: Recent[] = [];
  for (const item of value) {
    if (typeof item !== "object" || item === null) {
      continue;
    }
    const { id, name, address } = item as Record<string, unknown>;
    if (typeof id !== "string" || id === "" || list.some((seen) => seen.id === id)) {
      continue;
    }
    list.push({ id, name: text(name), address: text(address) });
  }
  return list.slice(0, RECENTS_MAX);
}

function text(value: unknown): string | null {
  return typeof value === "string" && value !== "" ? value : null;
}

/** 그 충전소를 맨 앞에 둔 목록. 이미 있으면 옮기고 이름과 주소를 새것으로 고친다. */
export function withVisit(list: readonly Recent[], visit: Recent): Recent[] {
  return [visit, ...list.filter((item) => item.id !== visit.id)].slice(0, RECENTS_MAX);
}

/** 그 충전소를 뺀 목록. */
export function withoutStation(list: readonly Recent[], id: string): Recent[] {
  return list.filter((item) => item.id !== id);
}
