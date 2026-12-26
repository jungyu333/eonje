/**
 * backend를 부르는 클라이언트. 주소, 파라미터, 응답의 타입이 스펙에서 온다 (`schema.d.ts`).
 *
 * Next 서버에서만 쓴다: backend는 공개되지 않는다 (design.md 9장 "화면의 기초").
 * 돌려받은 것은 `unwrap`(envelope.ts)에 넘겨 틀을 벗긴다.
 */
// 브라우저에서 도는 코드가 이 파일을 가져오면 빌드가 멈춘다. 브라우저에는 backend의 주소가 없다
import "server-only";

import createClient, { type Client } from "openapi-fetch";

import { apiBaseUrl } from "@/env";

import type { paths } from "./schema";

/**
 * 호출 하나를 기다리는 가장 긴 시간. backend는 쿼리 하나를 5초에서 끊고 500을 답하므로
 * 그보다 길어야 그 답을 받는다 (design.md 9장 "찾기 화면"). 환경마다 다른 값이 아니라 상수다.
 */
export const API_TIMEOUT_MS = 8000;

let client: Client<paths> | undefined;

/** 처음 부를 때 만든다. 모듈을 읽을 때 만들면 빌드가 backend의 주소를 요구한다. */
export function api(): Client<paths> {
  client ??= createClient<paths>({
    baseUrl: apiBaseUrl(),
    // 시간이 지나면 끊는다. 끊긴 호출은 던져지고 `unwrap`이 `unreachable`로 바꾼다.
    // 본문을 읽는 동안에도 걸린다: 머리만 오고 본문이 오지 않는 답도 끊긴다
    fetch: (request) => fetch(request, { signal: AbortSignal.timeout(API_TIMEOUT_MS) }),
  });
  return client;
}
