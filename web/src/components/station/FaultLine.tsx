import { TriangleAlert } from "lucide-react";
import type { ReactNode } from "react";

import { ICON_SLOT, ICON_SMALL } from "@/components/ui/icon";

/**
 * 고장을 말하는 줄 (web-design.md 7장 "고장의 줄"): 살구 바탕, 경고 아이콘, 굵은 글자.
 * 살구는 고장에만 쓴다. 죽은 충전소의 결론과 충전기 구역의 고장 줄이 같은 모양이다.
 */
export function FaultLine({
  children,
  className = "",
}: {
  children: ReactNode;
  className?: string;
}) {
  return (
    <p className={`flex items-start gap-3 bg-danger px-4 py-3 font-bold break-keep ${className}`}>
      <span className={ICON_SLOT}>
        <TriangleAlert aria-hidden className={ICON_SMALL} />
      </span>
      <span>{children}</span>
    </p>
  );
}
