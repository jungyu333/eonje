"use client";

import { ChevronLeft, ChevronRight } from "lucide-react";
import { Fragment, type MouseEvent, useRef } from "react";

import { LINK } from "@/components/ui/button";
import { Tag } from "@/components/ui/Tag";
import { type HeatCell, type Slot, sameSlot, slotIndex, slotName } from "@/station/pattern";
import { useSelectedSlot } from "@/station/useSelectedSlot";

import { levelClass } from "./levels";

const HOURS = Array.from({ length: 24 }, (_, hour) => hour);
const DOWS = ["월", "화", "수", "목", "금", "토", "일"];

/**
 * 이전과 다음 (web-design.md 7장 "고른 칸의 줄"): 누르는 자리는 44px이고 테두리가 없다.
 * 처음에는 테두리 있는 동그라미를 줄의 양 끝에 두었는데, 문장보다 단추가 먼저 보였다.
 * 올려 두면 바탕이 생기지 않고 아이콘의 색만 짙어진다.
 */
const STEP =
  "inline-flex size-touch flex-none cursor-pointer items-center justify-center rounded-pill text-tertiary transition-colors duration-fast ease-out hover:text-primary";

/**
 * 고른 칸의 줄과 히트맵 (web-design.md 4장 "시안", 7장 "히트맵").
 *
 * 세로가 요일(월~일), 가로가 0시~23시다. 칸의 짙기는 API의 단계이고 자료가 모자란 칸은 빗금이다.
 * 칸을 누르면 그 칸이 고른 칸이 되고 위의 줄이 그 칸의 문장으로 바뀐다. 처음에는 지금의 칸이다.
 * 브라우저에서 도는 까닭은 고른 칸을 기억해야 해서다 (`useSelectedSlot`).
 *
 * 칸마다 단추를 두지 않는다: 168개를 Tab으로 지나야 한다. 그림 전체가 초점 하나를 받고 화살표 키로
 * 칸을 옮긴다. 읽어 주는 프로그램에는 위의 줄이 바뀐 문장을 알리고, 전체는 "요일별로 글로 보기"가 말한다.
 */
export function PatternExplorer({
  cells,
  now,
}: {
  /** 168칸. 월요일 0시부터 일요일 23시까지 (`heatCells`). */
  cells: readonly HeatCell[];
  /** 응답의 `now`. 처음 고른 칸이고 "지금" 표시가 붙는 칸이다. */
  now: Slot;
}) {
  const { slot, isNow, select, step, key, reset } = useSelectedSlot(now);
  const grid = useRef<HTMLDivElement>(null);
  const first = useRef<HTMLElement>(null);
  const last = useRef<HTMLElement>(null);
  const picked = cells[slotIndex(slot)];

  // 누른 자리에서 가장 가까운 칸을 고른다. 좁은 화면의 칸은 12px쯤이라 칸 사이를 누르기 쉽다:
  // 칸 자신이 아니라 칸들이 놓인 네모 안의 자리로 계산한다
  const pick = (event: MouseEvent) => {
    const from = first.current?.getBoundingClientRect();
    const to = last.current?.getBoundingClientRect();
    if (!from || !to || to.right <= from.left || to.bottom <= from.top) {
      return;
    }
    const at = (value: number, start: number, end: number, count: number) =>
      Math.min(count - 1, Math.max(0, Math.floor(((value - start) / (end - start)) * count)));
    select({
      dow: at(event.clientY, from.top, to.bottom, DOWS.length) + 1,
      hour: at(event.clientX, from.left, to.right, HOURS.length),
    });
  };

  return (
    <div>
      {/* 문장이 왼쪽 끝에서 시작하고 두 단추는 오른쪽에 붙어 있다: 한 손가락으로 앞뒤를 오간다 */}
      <div className="flex items-center bg-subtle py-2 pr-1 pl-4">
        <p aria-live="polite" className="min-w-0 flex-1">
          <b className="font-bold">{slotName(slot)}</b>
          {isNow && (
            <>
              {" "}
              <Tag>지금</Tag>
            </>
          )}
          <span className="block text-caption text-secondary">
            {picked?.text ?? "기록이 충분하지 않아요"}
          </span>
        </p>
        <button type="button" aria-label="한 시간 앞" onClick={() => step(-1)} className={STEP}>
          <ChevronLeft aria-hidden className="size-icon" />
        </button>
        <button type="button" aria-label="한 시간 뒤" onClick={() => step(1)} className={STEP}>
          <ChevronRight aria-hidden className="size-icon" />
        </button>
      </div>
      {/* 지금일 때도 자리를 남긴다: 칸을 누를 때마다 아래의 그림이 밀리지 않는다 */}
      <p className={isNow ? "invisible" : undefined}>
        <button
          type="button"
          onClick={() => {
            reset();
            // 이 단추는 누르는 순간 감춰진다. 그대로 두면 키보드의 초점이 사라지므로 그림으로 옮긴다
            grid.current?.focus();
          }}
          tabIndex={isNow ? -1 : undefined}
          className={`${LINK} cursor-pointer`}
        >
          지금으로 돌아가기
        </button>
      </p>
      <div
        ref={grid}
        role="group"
        tabIndex={0}
        aria-label="요일과 시간의 그림. 화살표 키로 칸을 옮길 수 있어요"
        onClick={pick}
        onKeyDown={(event) => {
          // Alt, Ctrl, Cmd와 함께 누른 화살표는 브라우저의 것이다 (Alt+←는 뒤로 가기)
          if (event.altKey || event.ctrlKey || event.metaKey) {
            return;
          }
          if (key(event.key)) {
            // 화살표 키가 화면을 굴리지 않게 한다
            event.preventDefault();
          }
        }}
        // 그림 전체를 두르는 초점 테두리는 없다: 칸을 누른 뒤 화살표 키를 쓰면 그림에 큰 네모가 생겼다.
        // 키보드의 초점은 고른 칸의 테두리가 굵어지는 것으로 보인다
        className="group/heat grid touch-manipulation outline-none grid-cols-[max-content_repeat(24,minmax(0,1fr))] items-center gap-heatmap-sm md:gap-heatmap"
      >
        {/* 시각과 요일의 글자는 그림의 일부다. 읽어 주는 프로그램에는 위의 줄이 고른 칸을 말한다 */}
        <span />
        {HOURS.map((hour) => (
          <span
            key={hour}
            aria-hidden
            className="pb-1 text-micro leading-none whitespace-nowrap text-tertiary"
          >
            {hour % 6 === 0 ? `${hour}시` : ""}
          </span>
        ))}
        {DOWS.map((name, row) => (
          <Fragment key={name}>
            <span
              aria-hidden
              className={`pr-1 text-micro leading-none ${row + 1 === now.dow ? "font-heavy" : "text-tertiary"}`}
            >
              {name}
            </span>
            {HOURS.map((hour) => {
              const here = { dow: row + 1, hour };
              const index = slotIndex(here);
              return (
                <i
                  key={hour}
                  ref={index === 0 ? first : index === cells.length - 1 ? last : undefined}
                  aria-hidden
                  data-slot={`${here.dow}-${hour}`}
                  data-on={sameSlot(here, slot)}
                  className={`block aspect-square cursor-pointer ${levelClass(cells[index]?.level ?? null)} data-[on=true]:relative data-[on=true]:z-1 data-[on=true]:outline-2 data-[on=true]:outline-now group-focus-visible/heat:data-[on=true]:outline-3 md:data-[on=true]:outline-offset-1`}
                />
              );
            })}
          </Fragment>
        ))}
      </div>
    </div>
  );
}
