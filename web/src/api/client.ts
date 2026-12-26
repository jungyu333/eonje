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

let client: Client<paths> | undefined;

/** 처음 부를 때 만든다. 모듈을 읽을 때 만들면 빌드가 backend의 주소를 요구한다. */
export function api(): Client<paths> {
  client ??= createClient<paths>({ baseUrl: apiBaseUrl() });
  return client;
}
