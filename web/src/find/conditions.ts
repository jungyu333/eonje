/**
 * 찾기 화면의 조건. 주소의 쿼리가 이 화면의 상태 전부다 (design.md 9장 "찾기 화면").
 *
 * 이름은 API의 것 그대로이고 값은 주소에 적힌 글자 그대로다. 웹은 값을 검사하지 않는다:
 * 틀린 값은 API가 `400 invalid`의 `fields`로 알려 주고, 그 이름을 빼고 다시 부른다.
 * 이 파일은 주소와 조건 사이를 오가는 함수만 갖는다. 화면도 API도 모른다.
 */
import type { operations } from "@/api/schema";

/** 주소에 두는 이름. 주소에 적는 순서이기도 하다. `page_size`는 주소에 없다. */
export const CONDITION_KEYS = [
  "q",
  "sigungu_code",
  "facility",
  "speed",
  "restricted",
  "page",
] as const;

export type ConditionKey = (typeof CONDITION_KEYS)[number];

/** 주소에서 읽은 조건. 없는 이름은 키가 없다. 값은 빈 글자가 아니다. */
export type Conditions = Partial<Record<ConditionKey, string>>;

/** Next가 화면에 넘기는 쿼리의 모양. 같은 이름이 여러 번 오면 배열이다. */
export type SearchParams = Record<string, string | string[] | undefined>;

/** 한 페이지의 줄 수. 주소에 두지 않고 화면이 정한다. API의 기본값과 같다. */
export const PAGE_SIZE = 20;

/**
 * 주소의 쿼리에서 조건을 읽는다. 모르는 이름은 버린다.
 * 같은 이름이 여러 번 오면 마지막 것을 쓴다 (backend가 그렇게 읽는다). 빈 값은 없는 것이다.
 */
export function readConditions(searchParams: SearchParams): Conditions {
  const conditions: Conditions = {};
  for (const key of CONDITION_KEYS) {
    const raw = searchParams[key];
    const last = Array.isArray(raw) ? raw[raw.length - 1] : raw;
    const value = last?.trim();
    if (value) {
      conditions[key] = value;
    }
  }
  return conditions;
}

/** 찾을 것이 있는가. `page`만 있는 주소는 조건이 없는 것이다: 목록을 부르지 않는다. */
export function hasConditions(conditions: Conditions): boolean {
  return CONDITION_KEYS.some((key) => key !== "page" && conditions[key] !== undefined);
}

/** 조건을 주소로 바꾼다. 조건이 없으면 `/`다. 이름의 순서는 늘 같다. */
export function findHref(conditions: Conditions): string {
  const query = new URLSearchParams();
  for (const key of CONDITION_KEYS) {
    const value = conditions[key];
    if (value !== undefined) {
      query.set(key, value);
    }
  }
  const text = query.toString();
  return text === "" ? "/" : `/?${text}`;
}

/**
 * 조건 하나를 바꾼 조건. 값이 `undefined`면 그 조건을 뺀다.
 * 조건이 바뀌면 첫 페이지로 돌아간다 (`page`를 뺀다).
 */
export function withCondition(
  conditions: Conditions,
  key: Exclude<ConditionKey, "page">,
  value: string | undefined,
): Conditions {
  const next: Conditions = { ...conditions };
  delete next.page;
  if (value === undefined) {
    delete next[key];
  } else {
    next[key] = value;
  }
  return next;
}

/** 필터의 이름: 검색어와 페이지를 뺀 조건이다. */
const FILTER_KEYS = [
  "sigungu_code",
  "facility",
  "speed",
  "restricted",
] as const satisfies readonly ConditionKey[];

/** 필터가 하나라도 걸려 있는가. 검색어는 필터가 아니다. */
export function hasFilters(conditions: Conditions): boolean {
  return FILTER_KEYS.some((key) => conditions[key] !== undefined);
}

/** 필터를 모두 지운 조건. 검색어는 남기고 첫 페이지로 돌아간다. 검색어도 없으면 조건이 없는 것이다. */
export function withoutFilters(conditions: Conditions): Conditions {
  return conditions.q === undefined ? {} : { q: conditions.q };
}

/** 페이지를 옮긴 조건. 첫 페이지는 주소에 적지 않는다. */
export function withPage(conditions: Conditions, page: number): Conditions {
  const next: Conditions = { ...conditions };
  if (page <= 1) {
    delete next.page;
  } else {
    next.page = String(page);
  }
  return next;
}

/**
 * API가 틀렸다고 한 이름을 뺀 조건. 뺀 것이 없으면 `null`이다: 고칠 수 없는 요청이고,
 * 같은 주소로 다시 보내면 끝나지 않는다.
 */
export function withoutFields(
  conditions: Conditions,
  fields: readonly string[],
): Conditions | null {
  const next: Conditions = { ...conditions };
  let removed = false;
  for (const key of CONDITION_KEYS) {
    if (fields.includes(key) && next[key] !== undefined) {
      delete next[key];
      removed = true;
    }
  }
  return removed ? next : null;
}

/** 쉼표로 이은 값(`sigungu_code`, `facility`)을 나눈다. 없으면 빈 목록이다. */
export function listValues(value: string | undefined): string[] {
  return value === undefined ? [] : value.split(",").filter((item) => item !== "");
}

/** 마지막 페이지의 번호. 찾은 것이 없어도 1이다. */
export function lastPage(count: number, pageSize: number): number {
  return Math.max(1, Math.ceil(count / pageSize));
}

type StationListQuery = NonNullable<operations["stations_list"]["parameters"]["query"]>;

/**
 * API에 넘길 쿼리. 값은 주소에 적힌 글자 그대로 간다 (`page=abc`도): 숫자나 참·거짓으로
 * 바꾸지 않는다. 바꾸려면 웹이 값을 검사해야 하고, 그 검사는 API가 이미 한다.
 * 그래서 타입만 여기서 맞춘다.
 */
export function toApiQuery(conditions: Conditions): StationListQuery {
  const { page, ...rest } = conditions;
  const query: Record<string, string | number> = { ...rest, page_size: PAGE_SIZE };
  if (page !== undefined) {
    query.page = page;
  }
  return query as StationListQuery;
}
