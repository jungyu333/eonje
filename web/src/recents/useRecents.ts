"use client";

import { useSyncExternalStore } from "react";

import type { Recent } from "./recents";
import { readRecents, subscribeRecents } from "./store";

/**
 * 최근 본 충전소. 서버에서 그릴 때와 브라우저가 이어받는 첫 순간에는 `null`이다 (아직 모른다):
 * 그때 "기록이 없어요"를 그리면 기록이 있는 사람에게 빈 화면이 잠깐 보인다.
 */
export function useRecents(): Recent[] | null {
  return useSyncExternalStore(subscribeRecents, readRecents, () => null);
}
