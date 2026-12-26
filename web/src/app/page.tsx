import { redirect } from "next/navigation";

import { api } from "@/api/client";
import { unwrap } from "@/api/envelope";
import { dataOrThrow } from "@/api/failure";
import { FindHome } from "@/components/find/FindHome";
import { FindResults } from "@/components/find/FindResults";
import {
  type SearchParams,
  findHref,
  hasConditions,
  readConditions,
  toApiQuery,
  withoutFields,
} from "@/find/conditions";

/**
 * 찾기 (`/`). 주소의 쿼리가 이 화면의 상태 전부다 (design.md 9장 "찾기 화면").
 *
 * 조건이 없으면 목록을 부르지 않는다. 있으면 목록과 필터의 선택지를 한 번에 부른다.
 * API가 실패하면 던진다 (`error.tsx`가 받는다). 이 화면이 스스로 다루는 것은 틀린 값 하나다.
 */
export default async function FindPage({
  searchParams,
}: {
  // Next가 만들어 주는 `PageProps<"/">`를 쓰지 않는다: 그 타입은 dev나 build가 돈 뒤에야 생겨서
  // 깨끗한 체크아웃에서 타입 검사가 먼저 돌면 없다 (CI가 그 순서다)
  searchParams: Promise<SearchParams>;
}) {
  const conditions = readConditions(await searchParams);

  if (!hasConditions(conditions)) {
    const districts = dataOrThrow(await unwrap(api().GET("/v1/districts")));
    return <FindHome districts={districts.results} />;
  }

  const [list, districts, facilities] = await Promise.all([
    unwrap(api().GET("/v1/stations", { params: { query: toApiQuery(conditions) } })),
    unwrap(api().GET("/v1/districts")),
    unwrap(api().GET("/v1/facilities")),
  ]);

  if (!list.ok && list.reason === "invalid") {
    // 틀린 값을 빼고 고친 주소로 다시 보낸다. 뺄 것이 없으면 고칠 수 없다: 아래에서 던진다
    const fixed = withoutFields(conditions, Object.keys(list.fields ?? {}));
    if (fixed !== null) {
      redirect(findHref(fixed));
    }
  }

  return (
    <FindResults
      conditions={conditions}
      list={dataOrThrow(list)}
      districts={dataOrThrow(districts).results}
      facilities={dataOrThrow(facilities).results}
    />
  );
}
