"use client";

import { RecentRows } from "@/components/my/RecentRows";
import { RECENTS_ON_HOME } from "@/recents/recents";
import { useRecents } from "@/recents/useRecents";

/**
 * 찾기의 첫 화면에 보이는 최근 본 충전소 (다섯 곳까지. web-design.md 4장 "와이어프레임").
 * 다시 온 사람이 같은 충전소를 바로 연다. 기록이 없으면 이름표도 없다: 처음 온 사람의 화면에는 아무것도 없다.
 */
export function HomeRecents() {
  const recents = useRecents();
  if (recents === null || recents.length === 0) {
    return null;
  }
  return (
    <section className="mt-5">
      <h2 className="text-caption font-bold text-secondary">최근 본 충전소</h2>
      <RecentRows recents={recents.slice(0, RECENTS_ON_HOME)} />
    </section>
  );
}
