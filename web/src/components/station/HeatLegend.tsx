import { periodLabel } from "@/station/pattern";

import { ChartInfo } from "./ChartInfo";

import { HATCH_CLASS, LEVELS, levelClass } from "./levels";

/**
 * 히트맵의 범례 (web-design.md 7장 "히트맵"): 한가함에서 붐빔까지의 다섯 칸, 자료가 모자란 칸의 빗금,
 * 언제 기준인지, 그리고 줄 끝의 ⓘ(이 그림이 무엇이고 자료가 어디서 왔는지). 기간은 한 번만, 작게 적는다 (web-design.md 8장).
 */
export function HeatLegend({ period }: { period: { start: string; end: string; weeks: number } }) {
  return (
    <div className="relative mt-3 flex flex-wrap items-center gap-2 text-micro text-tertiary">
      <span>한가함</span>
      <span aria-hidden className="inline-flex gap-heatmap-sm">
        {LEVELS.map((level) => (
          <i key={level} className={`block size-3 ${levelClass(level)}`} />
        ))}
      </span>
      <span>붐빔</span>
      <i aria-hidden className={`ml-2 block size-3 ${HATCH_CLASS}`} />
      <span>자료 부족</span>
      {/* 기간과 ⓘ는 함께 다음 줄로 넘어간다: ⓘ만 홀로 넘어가지 않는다 */}
      <span className="ml-auto inline-flex items-center gap-2">
        {periodLabel(period)}
        <ChartInfo weeks={period.weeks} />
      </span>
    </div>
  );
}
