/**
 * 응답의 틀(`code`, `message`, `data`)을 벗기는 한 곳 (design.md 9장 "응답의 틀", "화면의 기초").
 *
 * 화면의 코드는 틀의 세 필드를 읽지 않는다. 성공이면 `data`를, 실패면 `reason`을 받는다.
 * `message`는 개발자가 읽는 글이라 화면에 넘기지 않는다.
 */
import type { components } from "./schema";

/** backend가 주는 실패의 까닭. 한번 내보낸 값은 바뀌지 않는다. */
export type ApiReason = components["schemas"]["ErrorReason"];

/**
 * 화면이 받는 실패의 까닭. `unreachable`은 웹이 붙인 값이다: backend에 닿지 못했거나
 * 답이 틀의 모양이 아니다 (앞단의 프록시가 답한 502 등).
 */
export type FailureReason = ApiReason | "unreachable";

export type ApiResult<T> =
  | { ok: true; data: T }
  | {
      ok: false;
      /** HTTP 상태 코드. 응답을 받지 못했으면 null이다. */
      status: number | null;
      reason: FailureReason;
      /** 입력이 틀린 요청(invalid)에만 있다. 키는 파라미터의 이름이다. */
      fields?: Record<string, string[]>;
    };

type Envelope<T> = { code: number; message: string; data: T };

type Fetched<T> = {
  data?: Envelope<T>;
  error?: unknown;
  response: Response;
};

/**
 * `api().GET(...)`이 돌려준 약속을 받아 틀을 벗긴다. 던지지 않는다: 실패도 값으로 돌려준다.
 *
 * backend가 웹보다 새 버전이면 `reason`에 타입에 없는 값이 올 수 있다.
 * 화면은 모르는 값을 "그 밖의 오류"로 다룬다.
 */
export async function unwrap<T>(request: Promise<Fetched<T>>): Promise<ApiResult<T>> {
  let fetched: Fetched<T>;
  try {
    fetched = await request;
  } catch (cause) {
    // 주소를 찾지 못했거나 연결이 끊겼다. 까닭은 서버의 로그에만 남긴다
    console.error("api: request failed", cause);
    return { ok: false, status: null, reason: "unreachable" };
  }
  const { data, error, response } = fetched;
  // 타입은 스펙이 약속한 모양이고 실제로 온 것은 다를 수 있다 (주소가 다른 서비스를 가리킨다 등).
  // 틀이 아닌 200을 성공으로 넘기면 화면이 없는 data를 읽다가 죽는다
  if (isEnvelope(data)) {
    return { ok: true, data: data.data };
  }
  if (isError(error)) {
    const { reason, fields } = error.data;
    return fields === undefined
      ? { ok: false, status: response.status, reason }
      : { ok: false, status: response.status, reason, fields };
  }
  console.error("api: answer is not an envelope", response.status);
  return { ok: false, status: response.status, reason: "unreachable" };
}

/** 성공의 틀인가: 객체이고 `data`가 있다. `data`의 안쪽은 보지 않는다 (스펙과 backend의 테스트가 맡는다). */
function isEnvelope<T>(value: Envelope<T> | undefined): value is Envelope<T> {
  return typeof value === "object" && value !== null && "data" in value;
}

function isError(value: unknown): value is components["schemas"]["Error"] {
  if (typeof value !== "object" || value === null || !("data" in value)) {
    return false;
  }
  const data = (value as { data: unknown }).data;
  return (
    typeof data === "object" &&
    data !== null &&
    "reason" in data &&
    typeof (data as { reason: unknown }).reason === "string"
  );
}
