import Link from "next/link";

import type { components } from "@/api/schema";
import { StateMessage } from "@/components/state/StateMessage";
import { StationRow } from "@/components/station/StationRow";
import { StripLegend } from "@/components/station/StripLegend";
import { PRIMARY_BUTTON } from "@/components/ui/button";
import { PENDING_GROUP, PENDING_LIST } from "@/components/ui/pending";
import { PendingMark } from "@/components/ui/PendingMark";
import { CONDITION_KEYS, type Conditions, findHref, withPage } from "@/find/conditions";

import { FilterBar } from "./FilterBar";
import type { Option } from "./OptionList";
import { Pager } from "./Pager";
import { SearchBox } from "./SearchBox";

type StationList = components["schemas"]["StationList"];

/**
 * 조건이 있는 찾기: 검색창, 필터, 목록, 이전과 다음 (web-design.md 4장 "와이어프레임").
 * 받은 것을 그리기만 한다. 부르는 것과 틀린 주소를 고치는 것은 화면(`app/page.tsx`)이 한다.
 */
export function FindResults({
  conditions,
  list,
  districts,
  facilities,
}: {
  conditions: Conditions;
  list: StationList;
  districts: readonly Option[];
  facilities: readonly Option[];
}) {
  return (
    <div className={PENDING_GROUP}>
      <h1 className="mb-3 text-title leading-tight font-heavy tracking-snug">찾기</h1>
      <SearchBox id="find-search" q={conditions.q} keep={conditions} />
      <div className="mt-3">
        <FilterBar conditions={conditions} districts={districts} facilities={facilities} />
      </div>
      {/* 필터, 페이지, 검색이 기다리는 동안 앞의 목록을 흐리게 둔다. 자리를 비우지 않는다 */}
      <div className={PENDING_LIST}>
        <Body conditions={conditions} list={list} />
      </div>
    </div>
  );
}

function Body({ conditions, list }: { conditions: Conditions; list: StationList }) {
  const count = list.count.toLocaleString("ko-KR");
  const quoted = conditions.q === undefined ? "" : `"${conditions.q}" `;

  if (list.count === 0) {
    // 검색어 말고 다른 조건이 있으면 그것만 지워 검색어로 다시 찾는다. 없으면 첫 화면으로 간다
    const { q } = conditions;
    const filtered = CONDITION_KEYS.some(
      (key) => key !== "q" && key !== "page" && conditions[key] !== undefined,
    );
    const onlyQuery = q !== undefined && filtered;
    return (
      <div className="mt-6">
        <StateMessage
          title={
            conditions.q === undefined
              ? "조건에 맞는 충전소가 없어요"
              : `"${conditions.q}"에 맞는 충전소가 없어요`
          }
          description="이름의 일부나 도로 이름으로 다시 찾아 보세요."
        >
          <Link href={onlyQuery ? findHref({ q }) : "/"} className={PRIMARY_BUTTON}>
            조건 지우기
            <PendingMark scope="list" />
          </Link>
        </StateMessage>
      </div>
    );
  }

  if (list.results.length === 0) {
    // 찾은 것은 있는데 이 페이지에는 없다: 끝을 넘었다 (web-design.md 4장 "막힌 곳과 나가는 길")
    return (
      <div className="mt-6">
        <StateMessage
          title="마지막 페이지를 지났어요"
          description={`찾은 충전소는 ${count}곳이에요.`}
        >
          <Link href={findHref(withPage(conditions, 1))} className={PRIMARY_BUTTON}>
            첫 페이지로
            <PendingMark scope="list" />
          </Link>
        </StateMessage>
      </div>
    );
  }

  return (
    <>
      {/* 개수 줄은 개수만 말한다. 위의 24px이 조건과 결과를 가른다 (web-design.md 7장 "하루 띠") */}
      <p className="mt-5 text-caption text-secondary">
        {quoted}
        {count}곳
      </p>
      {/* 띠를 읽는 법은 목록 위에 한 번만 적는다. 집계가 없으면 띠가 없으므로 범례도 없다 */}
      {list.period !== null && <StripLegend dow={list.now.dow} />}
      <ul>
        {list.results.map((station) => (
          <li key={station.id}>
            <StationRow station={station} nowHour={list.now.hour} strip={list.period !== null} />
          </li>
        ))}
      </ul>
      <Pager
        conditions={conditions}
        page={list.page}
        count={list.count}
        pageSize={list.page_size}
      />
    </>
  );
}
