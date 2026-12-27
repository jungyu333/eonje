import { Navigation } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import { cache } from "react";

import { api } from "@/api/client";
import { unwrap } from "@/api/envelope";
import { dataOrThrow } from "@/api/failure";
import { BackLink } from "@/components/station/BackLink";
import { ChargerSection } from "@/components/station/ChargerSection";
import { Conclusion } from "@/components/station/Conclusion";
import { DaySentences } from "@/components/station/DaySentences";
import { HeatLegend } from "@/components/station/HeatLegend";
import { RecordVisit } from "@/components/station/RecordVisit";
import { PatternExplorer } from "@/components/station/PatternExplorer";
import { Section } from "@/components/station/Section";
import { ShareButton } from "@/components/station/ShareButton";
import { SpeedSwitch } from "@/components/station/SpeedSwitch";
import { StationHead } from "@/components/station/StationHead";
import { StationInfo } from "@/components/station/StationInfo";
import { LINK, PRIMARY_BUTTON_SMALL } from "@/components/ui/button";
import { ICON_SMALL } from "@/components/ui/icon";
import { PENDING_GROUP, PENDING_LIST, PENDING_SELF } from "@/components/ui/pending";
import { PendingMark } from "@/components/ui/PendingMark";
import { type SearchParams, findHref } from "@/find/conditions";
import { directionsHref } from "@/station/links";
import {
  conclusionFor,
  hasSpeedSwitch,
  heatCells,
  patternOf,
  readSpeed,
  stayText,
} from "@/station/pattern";
import { SOURCE_TEXT } from "@/station/source";

// Next가 만들어 주는 `PageProps`를 쓰지 않는다 (CLAUDE.md): 빌드 전의 타입 검사에는 없다
type Props = { params: Promise<{ id: string }>; searchParams: Promise<SearchParams> };

/** 제목과 화면이 같은 충전소를 읽는다. 한 요청 안에서는 한 번만 부른다. */
const loadStation = cache((id: string) =>
  unwrap(api().GET("/v1/stations/{stat_id}", { params: { path: { stat_id: stationId(id) } } })),
);

/**
 * 주소의 ID를 푼다. Next는 주소의 구간을 인코딩된 채로 넘기고 API를 부르는 쪽이 한 번 더 인코딩한다:
 * 풀지 않으면 빈칸이나 한글이 든 ID가 두 번 인코딩되어 없는 충전소가 된다. 풀 수 없는 글자(`%E0%`)는
 * 그대로 둔다: 그런 ID는 없으므로 API가 없는 충전소라고 답한다.
 */
function stationId(raw: string): string {
  try {
    return decodeURIComponent(raw);
  } catch {
    return raw;
  }
}

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const result = await loadStation((await params).id);
  if (result.ok) {
    return { title: result.data.name ?? "이름 없는 충전소" };
  }
  // 그 밖의 실패는 화면이 던진다. 여기서는 제목만 정한다
  return result.reason === "station_not_found" ? { title: "이 충전소를 찾을 수 없어요" } : {};
}

/**
 * 충전소 상세 (`/stations/{id}`. design.md 9장 "상세 화면", web-design.md 4장 "상세 화면의 순서").
 *
 * 순서는 갈 수 있는 곳인가, 결론, 요일과 시간, 충전기, 기본 정보다. 주소의 `speed`가 볼 종류를 고른다.
 * 없는 충전소는 `404`다 (이 폴더의 `not-found.tsx`). 그 밖의 실패는 던진다 (`error.tsx`).
 */
export default async function StationPage({ params, searchParams }: Props) {
  const result = await loadStation((await params).id);
  if (!result.ok && result.reason === "station_not_found") {
    notFound();
  }
  const detail = dataOrThrow(result);

  const view = patternOf(detail, readSpeed((await searchParams).speed, detail));
  const sentence = conclusionFor(view.conclusion, detail.now.dow);
  const stay = stayText(view.occupancy?.avg_session_seconds ?? null);
  const directions = directionsHref(detail);

  return (
    <article className={PENDING_GROUP}>
      <RecordVisit id={detail.id} name={detail.name} address={detail.address} />
      <div className="flex items-center justify-between">
        <BackLink />
        {/* 하는 일은 오른쪽에 모은다. 맨 아래에 두면 충전기와 기본 정보를 다 지나야 나온다 */}
        <div className="flex items-center gap-2">
          {directions !== null && (
            <a
              href={directions}
              target="_blank"
              rel="noopener noreferrer"
              className={PRIMARY_BUTTON_SMALL}
            >
              <Navigation aria-hidden className={ICON_SMALL} />
              길찾기
            </a>
          )}
          <ShareButton title={detail.name ?? "충전소"} />
        </div>
      </div>
      <StationHead detail={detail} view={view} />
      {hasSpeedSwitch(detail) && (
        <div className="mt-4">
          <SpeedSwitch id={detail.id} speed={view.speed} />
        </div>
      )}
      {/* 종류를 바꾸는 동안 앞의 결론과 그림을 흐리게 둔다. 자리를 비우지 않는다 */}
      <div className={PENDING_LIST}>
        {sentence !== null && (
          <div className="mt-5">
            <Conclusion sentence={sentence} />
          </div>
        )}
        {view.occupancy !== null && (
          <Section title="요일과 시간">
            <PatternExplorer cells={heatCells(view.occupancy.cells)} now={detail.now} />
            <HeatLegend period={view.occupancy.period} />
            {stay !== null && <p className="mt-4">{stay}.</p>}
            {view.days !== null && <DaySentences days={view.days} />}
          </Section>
        )}
      </div>
      <ChargerSection detail={detail} />
      <StationInfo detail={detail} />
      {detail.sigungu_code !== null && (
        <Section>
          <Link
            href={findHref({ sigungu_code: detail.sigungu_code })}
            className={`${LINK} ${PENDING_SELF}`}
          >
            이 동네의 다른 충전소
            <PendingMark />
          </Link>
        </Section>
      )}
      {/* 히트맵이 없는 충전소에서도 보인다: ⓘ 안의 출처는 히트맵과 함께만 나온다 */}
      <p className="mt-6 text-micro text-tertiary">{SOURCE_TEXT}</p>
    </article>
  );
}
