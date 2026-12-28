import { Lock } from "lucide-react";
import Link from "next/link";

import type { components } from "@/api/schema";
import { ICON_SMALL } from "@/components/ui/icon";
import { PENDING_SELF } from "@/components/ui/pending";
import { PendingMark } from "@/components/ui/PendingMark";
import { countLabel } from "@/station/chargers";

import { DayStrip } from "./DayStrip";

type Row = components["schemas"]["StationRow"];

/**
 * 충전소 한 줄 (web-design.md 4장 "와이어프레임", 7장 "충전소 한 줄"). 줄 전체가 상세로 가는 링크다.
 *
 * 이름, 한마디, 종류와 대수·주소, 하루 띠다. 한마디는 API의 문장을 그대로 쓰고(`summary.text`),
 * 웹은 `kind`로 글자의 짙기만 정한다. 찾기 밖의 화면(내 충전소, 둘러보기)에서도 이 줄을 쓴다.
 */
export function StationRow({
  station,
  nowHour,
  strip = true,
}: {
  station: Row;
  /** 목록 응답의 `now.hour`. 띠에서 지금의 칸을 가리킨다. */
  nowHour: number;
  /**
   * 하루 띠를 그릴지. 집계가 통째로 없으면(목록 응답의 `period`가 `null`) 그리지 않는다:
   * 모든 줄이 설명 없는 빗금이 된다 (web-design.md 4장 "막힌 곳과 나가는 길").
   */
  strip?: boolean;
}) {
  // 패턴을 말하는 문장(`free`)만 짙다. 고장과 기록 없음은 흐린 글자다
  const quiet = station.summary.kind !== "free";
  // 죽은 충전소는 집계가 있어도 띠를 그리지 않는다: 찬 적이 없어 모두 "여유"로 칠해진다 (web-design.md 7장)
  const levels = station.out_of_service ? null : (station.occupancy?.today_levels ?? null);
  const where = [countLabel(station.charger_count), station.address].filter(Boolean).join(", ");

  return (
    <Link
      href={`/stations/${encodeURIComponent(station.id)}`}
      className={`group block border-b py-4 ${PENDING_SELF}`}
    >
      <PendingMark />
      <div className="md:flex md:items-baseline md:justify-between md:gap-3">
        {/* 이름은 자르지 않고 줄을 바꾼다. 같은 이름이 이어지므로 아래의 주소가 꼭 있다 */}
        <p className="text-heading leading-tight font-bold break-keep group-hover:underline">
          {station.name ?? "이름 없는 충전소"}
          {station.restricted === true && (
            <>
              {/* 줄이 바뀌지 않는 빈칸: 읽어 주는 이름에서 이름과 붙지 않고, 자물쇠만 다음 줄로 떨어지지 않는다 */}
              {"\u00A0"}
              {/* 자리의 높이가 글 한 줄이라 아이콘이 그 줄의 가운데에 온다. 내용은 목록의 답에 없다:
                  상세의 경고가 같은 자물쇠와 함께 말한다 */}
              <span
                role="img"
                aria-label="이용 제한"
                title="이용 제한"
                className="inline-flex h-[1lh] items-center align-top text-tertiary"
              >
                <Lock aria-hidden className={ICON_SMALL} />
              </span>
            </>
          )}
        </p>
        <p
          className={
            quiet
              ? "text-caption text-tertiary md:whitespace-nowrap"
              : "text-caption font-bold md:whitespace-nowrap"
          }
        >
          {station.summary.text}
        </p>
      </div>
      <p className={`mt-1 text-caption text-tertiary ${strip ? "mb-2" : ""}`}>{where}</p>
      {strip && <DayStrip levels={levels} nowHour={nowHour} />}
    </Link>
  );
}
