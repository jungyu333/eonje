"use client";

import { Info } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";

import { SOURCE_TEXT } from "@/station/source";

/**
 * 히트맵의 ⓘ와 설명 상자 (web-design.md 4장 "막힌 곳과 나가는 길"). 누르면 이 그림이 무엇인지와
 * 자료의 출처가 열린다 (NFR-30). 바깥을 누르거나 Esc를 누르면 닫히고, Esc로 닫으면 초점이 단추로 돌아온다.
 * 범례의 줄 끝에 놓인다. 상자의 자리는 단추가 아니라 범례의 줄(`relative`인 부모)이 정한다: 줄의 오른쪽 끝에
 * 맞춰 아래로 열리므로 단추가 어디에 있어도 화면 밖으로 나가지 않는다.
 */
export function ChartInfo({ weeks }: { weeks: number }) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLSpanElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const id = useId();

  useEffect(() => {
    if (!open) {
      return;
    }
    const onPointer = (event: PointerEvent) => {
      if (!root.current?.contains(event.target as Node)) {
        setOpen(false);
      }
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false);
        button.current?.focus();
      }
    };
    document.addEventListener("pointerdown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  return (
    <span ref={root} className="inline-flex">
      {/* 누르는 자리는 44px이고, 위아래의 음수 여백으로 범례의 줄 높이를 늘리지 않는다 */}
      <button
        ref={button}
        type="button"
        aria-label="이 그림에 대해"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => setOpen((now) => !now)}
        className="-my-3 -mr-3 inline-flex size-touch cursor-pointer items-center justify-center rounded-pill transition-colors duration-fast ease-out hover:text-primary"
      >
        <Info aria-hidden className="size-icon-sm" />
      </button>
      {open && (
        <span
          id={id}
          role="note"
          className="absolute top-full right-0 z-popover mt-2 block w-popover max-w-[calc(100vw-var(--space-6))] border border-strong bg-base px-4 py-3 text-caption text-primary"
        >
          지난 {weeks}주 동안 이 충전소가 요일과 시간마다 얼마나 붐볐는지 보여 드려요.
          <span className="mt-1 block text-tertiary">{SOURCE_TEXT}</span>
        </span>
      )}
    </span>
  );
}
