"use client";

import Link from "next/link";
import { useCallback, useRef } from "react";

import { StateMessage } from "@/components/state/StateMessage";
import { PRIMARY_BUTTON, TEXT_BUTTON } from "@/components/ui/button";
import { useRecents } from "@/recents/useRecents";
import { clearRecents } from "@/recents/store";

import { RecentRows } from "./RecentRows";

/**
 * 내 충전소의 최근 본 충전소 (스무 곳까지. web-design.md 4장 "막힌 곳과 나가는 길").
 * 기록이 없으면 여기에 무엇이 쌓이는지와 찾기로 가는 단추다. 기록을 읽기 전에는 아무것도 그리지 않는다.
 */
export function MyRecents() {
  const recents = useRecents();
  // 방금 지웠는가. 지우면 누른 단추가 사라지므로 초점을 빈 화면의 링크로 옮긴다 (처음부터 빈 화면이면 옮기지 않는다)
  const cleared = useRef(false);
  const focusAfterClear = useCallback((link: HTMLAnchorElement | null) => {
    if (link !== null && cleared.current) {
      cleared.current = false;
      link.focus();
    }
  }, []);
  if (recents === null) {
    return null;
  }
  if (recents.length === 0) {
    return (
      <StateMessage
        as="h2"
        title="최근 본 충전소가 여기에 모여요"
        description="충전소를 열어 보면 다음에 바로 다시 열 수 있어요."
      >
        <Link ref={focusAfterClear} href="/" className={PRIMARY_BUTTON}>
          충전소 찾기
        </Link>
      </StateMessage>
    );
  }
  return (
    <section>
      <h2 className="text-caption font-bold text-secondary">최근 본 충전소</h2>
      <RecentRows recents={recents} />
      <button
        type="button"
        onClick={() => {
          cleared.current = true;
          clearRecents();
        }}
        className={`${TEXT_BUTTON} mt-1`}
      >
        기록 지우기
      </button>
    </section>
  );
}
