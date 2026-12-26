"use client";

import { useId, useState } from "react";

import { findHref } from "@/find/conditions";

import { type Option, OptionList } from "./OptionList";

/**
 * 첫 화면의 "동네로 찾기": 누르면 지역의 목록이 그 자리에 펼쳐진다 (design.md 9장 "찾기 화면").
 * 필터 줄의 "지역"과 같은 목록이다. 고르면 그 지역의 목록으로 가고 기록에 쌓인다.
 */
export function DistrictFinder({ districts }: { districts: readonly Option[] }) {
  const [open, setOpen] = useState(false);
  const panelId = useId();
  return (
    <div>
      <button
        type="button"
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen(!open)}
        className="inline-flex min-h-touch cursor-pointer items-center font-bold text-main underline underline-offset-4"
      >
        동네로 찾기
      </button>
      <div id={panelId}>
        {open && (
          <OptionList
            label="지역"
            options={districts}
            selected={[]}
            hrefOf={(code) => findHref({ sigungu_code: code })}
            replace={false}
          />
        )}
      </div>
    </div>
  );
}
