import { periodLabel } from "@/station/pattern";

import { HATCH_CLASS, LEVELS, levelClass } from "./levels";

/**
 * 히트맵의 범례 (web-design.md 7장 "히트맵"): 한가함에서 붐빔까지의 다섯 칸, 자료가 모자란 칸의 빗금,
 * 그리고 언제 기준인지. 기간은 한 번만, 작게 적는다 (web-design.md 8장).
 */
export function HeatLegend({ period }: { period: { start: string; end: string } }) {
  return (
    <p className="mt-3 flex flex-wrap items-center gap-2 text-micro text-tertiary">
      <span>한가함</span>
      <span aria-hidden className="inline-flex gap-heatmap-sm">
        {LEVELS.map((level) => (
          <i key={level} className={`block size-3 ${levelClass(level)}`} />
        ))}
      </span>
      <span>붐빔</span>
      <i aria-hidden className={`ml-2 block size-3 ${HATCH_CLASS}`} />
      <span>자료 부족</span>
      <span className="ml-auto">{periodLabel(period)}</span>
    </p>
  );
}
