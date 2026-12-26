/**
 * API의 실패를 오류 화면으로 넘기는 한 곳 (design.md 9장 "찾기 화면").
 *
 * 화면은 실패를 받아 그리지 않는다. 스스로 다룰 `reason`(찾기의 `invalid`, 상세의
 * `station_not_found`)을 먼저 보고, 남은 것은 여기서 던진다: `error.tsx`가 받는다.
 */
import type { ApiResult, FailureReason } from "./envelope";

/** 던져지는 값. 서버의 로그에 남고 브라우저에는 가지 않는다 (Next가 글을 지운다). */
export class ApiFailure extends Error {
  readonly status: number | null;
  readonly reason: FailureReason;

  constructor(status: number | null, reason: FailureReason) {
    super(`api: ${reason} (${status ?? "no answer"})`);
    this.name = "ApiFailure";
    this.status = status;
    this.reason = reason;
  }
}

/** 성공이면 `data`를 돌려주고 실패면 던진다. */
export function dataOrThrow<T>(result: ApiResult<T>): T {
  if (result.ok) {
    return result.data;
  }
  throw new ApiFailure(result.status, result.reason);
}
