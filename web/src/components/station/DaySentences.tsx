import { ChevronDown } from "lucide-react";

import type { components } from "@/api/schema";
import { dowName } from "@/station/pattern";

type DaySentence = components["schemas"]["DaySentence"];

/**
 * 요일별로 글로 보기 (web-design.md 4장 "와이어프레임"): 히트맵 아래에 접어 둔 글이다. 요일마다 한 문장.
 * 색만으로 뜻을 전하지 않기 위한 것이고 화면을 읽어 주는 프로그램이 읽는 것이다.
 * 브라우저의 `details`라서 스크립트 없이 펴고 접힌다.
 */
export function DaySentences({ days }: { days: readonly DaySentence[] }) {
  if (days.length === 0) {
    return null;
  }
  return (
    <details className="group mt-3">
      <summary className="flex min-h-touch cursor-pointer list-none items-center gap-1 font-bold [&::-webkit-details-marker]:hidden">
        요일별로 글로 보기
        <ChevronDown
          aria-hidden
          className="size-icon transition-transform duration-fast ease-out group-open:rotate-180"
        />
      </summary>
      <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-2 pb-2 text-caption">
        {days.map((day) => (
          <div key={day.dow} className="contents">
            <dt className="font-bold">{dowName(day.dow)}</dt>
            <dd className="text-secondary">{day.text}</dd>
          </div>
        ))}
      </dl>
    </details>
  );
}
