import { LEVELS, levelClass } from "./levels";

/**
 * 붐비는 정도의 눈금: "여유", 다섯 단계의 칸, "붐빔" (web-design.md 7장 "히트맵"의 범례).
 * 히트맵의 범례와 찾기의 범례 줄이 함께 쓴다: 따로 적으면 두 화면의 낱말이 갈린다
 * (처음에는 상세만 "한가함"이었다). 줄이 바뀔 때 셋이 흩어지지 않게 한 덩어리로 묶는다.
 */
export function LevelScale() {
  return (
    <span className="inline-flex items-center gap-2">
      <span>여유</span>
      <span aria-hidden className="inline-flex gap-heatmap-sm">
        {LEVELS.map((level) => (
          <i key={level} className={`block size-3 ${levelClass(level)}`} />
        ))}
      </span>
      <span>붐빔</span>
    </span>
  );
}
