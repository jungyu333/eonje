"use client";

import { useEffect, useState } from "react";
import { useFormStatus } from "react-dom";

import { PENDING_DELAY_MS } from "@/components/ui/pending";

/**
 * 검색창의 "찾기" 단추 (web-design.md 7장 "상태 넷"의 "단추가 하는 중").
 * 누른 뒤 답이 늦으면 글자가 "찾는 중"으로 바뀌고 다시 눌리지 않는다. 도는 표시는 없다.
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
      className={`inline-flex cursor-pointer items-center rounded-pill bg-action font-bold whitespace-nowrap text-action transition-colors duration-fast ease-out hover:bg-action-hover active:bg-action-active aria-disabled:cursor-default ${compact ? "min-h-6 px-3 text-caption" : "min-h-touch px-4"}`}
    >
      {late ? "찾는 중" : "찾기"}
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
