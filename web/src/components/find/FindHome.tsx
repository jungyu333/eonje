import { DistrictFinder } from "./DistrictFinder";
import { HomeRecents } from "./HomeRecents";
import type { Option } from "./OptionList";
import { SearchBox } from "./SearchBox";

/**
 * 조건이 없는 찾기 (`/`): 한 문장, 검색창, "동네로 찾기" (web-design.md 4장 "와이어프레임", "시안").
 * 목록은 없다: 이름순 첫 장은 쓸모가 없다. 다시 온 사람에게는 최근 본 충전소가 아래에 보인다.
 */
export function FindHome({ districts }: { districts: readonly Option[] }) {
  return (
    <>
      <h1 className="mb-4 text-display-sm leading-tight font-heavy tracking-snug break-keep md:text-display md:tracking-tight">
        <span className="block">충전소가 언제 붐비는지</span>
        <span className="block">알려 드려요</span>
      </h1>
      <SearchBox id="find-search" />
      <div className="mt-3">
        <DistrictFinder districts={districts} />
      </div>
      <HomeRecents />
    </>
  );
}
