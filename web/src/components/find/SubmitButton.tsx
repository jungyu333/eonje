"use client";

import { Search } from "lucide-react";
import { useEffect, useState } from "react";
import { useFormStatus } from "react-dom";

import { ICON_SMALL } from "@/components/ui/icon";
import { PENDING_DELAY_MS } from "@/components/ui/pending";

/**
 * 검색창의 찾기 단추 (web-design.md 7장 "상태 넷"의 "단추가 하는 중"). 글자가 아니라 돋보기다:
 * 검색창 끝의 돋보기는 설명 없이 읽히고, 좁은 헤더에서 입력할 자리를 덜 차지한다. 이름("찾기")은
 * 읽어 주는 프로그램이 읽는다. 바탕은 없다: 메인 색 바탕의 단추는 화면에 하나이고 상세에서는 길찾기가 그것이다.
 * 누른 뒤 답이 늦으면 돋보기가 흐려지고 이름이 "찾는 중"으로 바뀌며 다시 눌리지 않는다. 도는 표시는 없다.
 * 기다리는 동안 찾기 화면의 목록도 흐려진다 (`data-pending`. `ui/pending.ts`).
 */
export function SubmitButton({ compact }: { compact: boolean }) {
  const { pending } = useFormStatus();
  const late = useLate(pending);
  return (
    <button
      type="submit"
      aria-disabled={pending ? "true" : undefined}
      data-pending={pending ? "list" : undefined}
      onClick={(event) => {
        if (pending) {
          event.preventDefault();
        }
      }}
      aria-label={late ? "찾는 중" : "찾기"}
      className={`inline-flex flex-none cursor-pointer items-center justify-center rounded-pill text-tertiary transition-colors duration-fast ease-out hover:text-primary aria-disabled:cursor-default ${compact ? "size-6" : "size-touch"}`}
    >
      <Search
        aria-hidden
        className={`${compact ? ICON_SMALL : "size-icon"} transition-opacity duration-fast ease-out ${late ? "opacity-pending" : ""}`}
      />
    </button>
  );
}

/** 기다린 지 `PENDING_DELAY_MS`가 지났는가. 그 전에 끝나면 한 번도 참이 되지 않는다. */
function useLate(pending: boolean): boolean {
  const [late, setLate] = useState(false);
  useEffect(() => {
    if (!pending) {
      return;
    }
    const timer = setTimeout(() => setLate(true), PENDING_DELAY_MS);
    return () => {
      clearTimeout(timer);
      setLate(false);
    };
  }, [pending]);
  return pending && late;
}
