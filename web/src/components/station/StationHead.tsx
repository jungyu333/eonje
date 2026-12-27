import type { components } from "@/api/schema";
import { facts, restrictionTitle } from "@/station/facts";
import type { PatternView } from "@/station/pattern";

type Detail = components["schemas"]["StationDetail"];

/**
 * 상세의 머리: 이름, 주소, 갈 수 있는 곳인가 (web-design.md 4장 "와이어프레임").
 * 갈 수 있는 곳인가가 결론보다 먼저다. 이용이 제한된 곳은 그 내용을 테두리 상자로 말한다.
 */
export function StationHead({ detail, view }: { detail: Detail; view: PatternView }) {
  const restriction = restrictionTitle(detail);
  const line = facts(detail, view).join(", ");
  return (
    <header>
      <h1 className="text-heading leading-tight font-bold break-keep">
        {detail.name ?? "이름 없는 충전소"}
      </h1>
      {detail.address !== null && (
        <p className="mt-1 text-caption text-secondary">{detail.address}</p>
      )}
      {line !== "" && <p className="text-caption text-secondary">{line}</p>}
      {restriction !== null && (
        // 살구 바탕은 고장에만 쓴다. 제한은 테두리만 있는 상자다 (web-design.md 7장)
        <p className="mt-4 border border-strong px-4 py-3 text-caption">
          <b className="font-bold">{restriction}.</b> {detail.restriction_detail}
        </p>
      )}
    </header>
  );
}
