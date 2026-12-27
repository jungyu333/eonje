"use client";

import { useEffect } from "react";

import { forgetStation } from "@/recents/store";

/**
 * 없는 충전소를 최근 본 충전소에서 지운다 (web-design.md 4장 "막힌 곳과 나가는 길"). 그리는 것은 없다.
 * 없는 충전소의 화면(`not-found.tsx`)은 ID를 받지 못하므로 주소에서 읽는다.
 * `usePathname`으로 읽지 않는다: 없는 화면 안에서 그 훅을 쓰면 개발 서버에서 화면이 같은 주소를 끝없이
 * 다시 불렀다 (재 봤다: 3초에 22번, 화면의 글이 사라진다). 화면이 놓일 때 `location`을 한 번 읽는다.
 */
export function ForgetStation() {
  useEffect(() => {
    const id = stationIdOf(window.location.pathname);
    if (id !== null) {
      forgetStation(id);
    }
  }, []);
  return null;
}

/** `/stations/{id}`의 ID. 그 모양이 아니면 `null`이다. */
export function stationIdOf(pathname: string): string | null {
  const raw = /^\/stations\/([^/]+)\/?$/.exec(pathname)?.[1];
  if (raw === undefined) {
    return null;
  }
  try {
    return decodeURIComponent(raw);
  } catch {
    return raw;
  }
}
