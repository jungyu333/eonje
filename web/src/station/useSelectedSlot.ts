"use client";

import { useState } from "react";

import { type Slot, moveByKey, moveSlot, sameSlot } from "./pattern";

/**
 * 히트맵에서 고른 칸 (design.md 9장 "상세 화면"). 상세에서 브라우저가 기억하는 것은 이것 하나다:
 * 누를 때마다 바뀌고, 칸의 문장이 응답에 모두 들어 있어 서버를 다시 부를 일이 없다.
 * 처음에는 지금의 칸이다. 옮기는 계산은 `pattern.ts`의 함수가 한다.
 */
export function useSelectedSlot(now: Slot) {
  const [slot, setSlot] = useState<Slot>(now);
  return {
    slot,
    /** 고른 칸이 지금인가. */
    isNow: sameSlot(slot, now),
    select: setSlot,
    /** 이전(-1)과 다음(+1). */
    step: (hours: number) => setSlot((current) => moveSlot(current, hours)),
    /** 화살표 키면 옮기고 참을 돌려준다. 다른 키면 그대로 두고 거짓이다. */
    key: (key: string): boolean => {
      const next = moveByKey(slot, key);
      if (next === null) {
        return false;
      }
      setSlot(next);
      return true;
    },
    /** 지금으로 돌아간다. */
    reset: () => setSlot(now),
  };
}
