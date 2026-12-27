"use client";

import { useLinkStatus } from "next/link";

/**
 * 링크가 기다리는 중이라는 표시. `<Link>` 안에 둔다 (`useLinkStatus`는 링크의 자손에서만 안다).
 * 보이는 것은 없다: `data-pending`을 단 빈 요소이고, 흐려지는 쪽이 CSS로 이것을 본다 (`ui/pending.ts`).
 *
 * `scope`가 `list`이면 찾기 화면의 목록이 흐려진다 (필터, 페이지). `self`이면 그 링크만 흐려진다.
 */
export function PendingMark({ scope = "self" }: { scope?: "self" | "list" }) {
  const { pending } = useLinkStatus();
  return pending ? <span hidden data-pending={scope} /> : null;
}
