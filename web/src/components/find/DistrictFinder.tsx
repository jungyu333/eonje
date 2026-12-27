"use client";

import { ChevronDown, MapPin } from "lucide-react";
import { useId, useState } from "react";

import { findHref } from "@/find/conditions";

import { type Option, OptionList } from "./OptionList";

/**
 * 첫 화면의 "동네로 찾기": 넓은 단추이고 누르면 지역의 목록이 바로 아래에 펼쳐진다 (design.md 9장
 * "찾기 화면", web-design.md 7장). 단추의 이름은 "동네로 찾기"뿐이고 아래의 글은 설명이다.
 * 필터 줄의 "지역"과 같은 목록이다. 고르면 그 지역의 목록으로 가고 기록에 쌓인다.
 */
export function DistrictFinder({ districts }: { districts: readonly Option[] }) {
  const [open, setOpen] = useState(false);
  const panelId = useId();
  const titleId = useId();
  const hintId = useId();
  return (
    <div>
      <button
        type="button"
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen(!open)}
        aria-labelledby={titleId}
        aria-describedby={hintId}
        className="group flex w-full cursor-pointer items-center gap-3 rounded-box bg-subtle px-4 py-3 text-left"
      >
        <MapPin aria-hidden className="size-icon flex-none text-secondary" />
        <span className="min-w-0">
          <span id={titleId} className="block font-bold">
            동네로 찾기
          </span>
          <span id={hintId} className="block text-caption text-secondary">
            구를 고르면 그 동네의 충전소가 나와요
          </span>
        </span>
        <ChevronDown
          aria-hidden
          className="ml-auto size-icon flex-none text-tertiary transition-transform duration-fast ease-out group-hover:text-primary group-aria-expanded:rotate-180"
        />
      </button>
      <div id={panelId} className={open ? "mt-3" : undefined}>
        {open && (
          <OptionList
            label="지역"
            options={districts}
            selected={[]}
            hrefOf={(code) => findHref({ sigungu_code: code })}
            replace={false}
            topLine={false}
          />
        )}
      </div>
    </div>
  );
}
