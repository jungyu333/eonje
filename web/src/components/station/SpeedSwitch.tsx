import Link from "next/link";

import { PendingMark } from "@/components/ui/PendingMark";
import { type Speed, SPEED_NAME, SPEEDS, stationHref } from "@/station/pattern";

/**
 * 전체, 급속, 완속 (web-design.md 7장 "상세와 찾기의 부품"): 알약 테두리 안의 세 칸이고 하나만 고른다.
 * 고른 칸은 필터의 고른 것과 같은 뒤집힌 바탕이다. 급속과 완속이 함께 있는 충전소에만 나온다.
 *
 * 상태가 아니라 다음 주소로 가는 링크다 (`?speed=fast`. design.md 9장 "상세 화면"): 서버가 그 종류의
 * 대수, 출력, 결론, 히트맵을 그린다. 기록에 쌓지 않고 스크롤을 옮기지 않는다.
 */
export function SpeedSwitch({ id, speed }: { id: string; speed: Speed }) {
  return (
    <nav aria-label="충전기 종류" className="inline-flex rounded-pill border border-strong p-1">
      {SPEEDS.map((option) => (
        <Link
          key={option}
          href={stationHref(id, option)}
          replace
          scroll={false}
          aria-current={option === speed ? "true" : undefined}
          className="inline-flex min-h-touch items-center rounded-pill px-4 text-caption font-bold transition-colors duration-fast ease-out hover:bg-subtle aria-[current=true]:bg-inverse aria-[current=true]:text-inverse"
        >
          {SPEED_NAME[option]}
          <PendingMark scope="list" />
        </Link>
      ))}
    </nav>
  );
}
