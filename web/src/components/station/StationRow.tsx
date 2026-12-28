import { Lock } from "lucide-react";
import Link from "next/link";

import type { components } from "@/api/schema";
import { ICON_SMALL } from "@/components/ui/icon";
import { PENDING_SELF } from "@/components/ui/pending";
import { PendingMark } from "@/components/ui/PendingMark";
import { countLabel } from "@/station/chargers";

import { DayStrip } from "./DayStrip";

/**
 * 글을 보이는 글자로 나눈다. 이 줄은 서버에서만 그린다 (찾기의 결과). 클라이언트 컴포넌트에서 쓰게
 * 되면 `Intl.Segmenter`가 없는 오래된 브라우저에서 이 모듈을 읽다가 멈춘다: 그때는 여기서 만들지 않는다.
 */
const LETTERS = new Intl.Segmenter("ko", { granularity: "grapheme" });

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
  const name = station.name ?? "이름 없는 충전소";
  // 이름의 마지막 글자 (자물쇠와 묶는다). 보이는 글자 단위로 자른다: 코드 단위로 자르면 이모지의
  // 뒤쪽이나 풀어 쓴 한글의 받침만 떨어진다
  const letters = Array.from(LETTERS.segment(name), (part) => part.segment);
  const last = letters.pop() ?? "";
  const head = letters.join("");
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
          {station.restricted === true ? (
            <>
              {head}
              {/* 마지막 글자와 자물쇠를 한 덩어리로 묶는다. 줄이 바뀌지 않는 빈칸만으로는 아이콘 앞에서
                  줄이 바뀐다 (폭 280~292px에서 자물쇠만 다음 줄로 갔다). 빈칸은 읽어 주는 이름에서
                  이름과 "이용 제한"을 띄운다 */}
              <span className="whitespace-nowrap">
                {last}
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
              </span>
            </>
          ) : (
            name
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
