import { dowName } from "@/station/pattern";

import { LevelScale } from "./LevelScale";
import { levelClass } from "./levels";

/** 범례에서 "지금"의 보기로 칠하는 단계. 옅은 쪽이어야 테두리가 읽힌다. */
const NOW_SAMPLE_LEVEL = 2;

/**
 * 찾기 목록 위의 범례 줄 (web-design.md 7장 "하루 띠"): 왼쪽에 요일의 말, 오른쪽에 눈금과 "지금"의 칸.
 *
 * 목록의 띠와 한마디는 최근 몇 주의 그 요일 것이다. "오늘"이라고 하면 오늘의 실제 상황으로 읽혀서
 * 요일의 이름으로 말한다. 빗금과 기간은 넣지 않는다: 빗금의 줄은 제 문장이 말하고 기간은 상세의 범례에 있다.
 * 자리가 모자라면 눈금이 다음 줄로 넘어가고, 넘어간 줄은 왼쪽에서 시작한다.
 *
 * 읽어 주는 프로그램에는 요일의 말만 남긴다. 눈금과 "지금"은 띠를 읽는 법인데 띠가 감춰져 있다
 * (DayStrip): 듣는 사람에게는 가리키는 것이 없는 낱말 셋이다.
 */
export function StripLegend({
  dow,
}: {
  /** 띠가 그린 요일 (1=월 ... 7=일). 응답의 `now.dow`다. */
  dow: number;
}) {
  const day = dowName(dow);
  return (
    <p className="mt-1 flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-micro text-tertiary">
      {/* 모르는 요일이면 말을 빼고 눈금만 둔다: "은 보통 이래요"를 그리지 않는다 */}
      {day !== "" && <span>{day}은 보통 이래요</span>}
      <span aria-hidden className="inline-flex items-center gap-3">
        <LevelScale />
        <span className="inline-flex items-center gap-2">
          {/* 띠의 지금 칸과 같은 테두리다 (DayStrip) */}
          <i
            className={`block size-3 ${levelClass(NOW_SAMPLE_LEVEL)} outline-2 -outline-offset-2 outline-now`}
          />
          <span>지금</span>
        </span>
      </span>
    </p>
  );
}
