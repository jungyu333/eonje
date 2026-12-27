import type { components } from "@/api/schema";
import { infoRows } from "@/station/facts";

import { Section } from "./Section";

type Detail = components["schemas"]["StationDetail"];

/**
 * 기본 정보 (web-design.md 7장 "상세와 찾기의 부품"): 이름(흐린 글자)과 값의 두 칸.
 * 값은 받은 그대로 적는다: 이용시간과 주소는 모양이 제각각이다 (web-design.md 4장 "실제 데이터에서 본 것").
 */
export function StationInfo({ detail }: { detail: Detail }) {
  const rows = infoRows(detail);
  const note = detail.note?.trim() ?? "";
  if (rows.length === 0 && note === "") {
    return null;
  }
  return (
    <Section title="기본 정보">
      <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-2 text-caption">
        {rows.map(([name, value]) => (
          <div key={name} className="contents">
            <dt className="text-tertiary">{name}</dt>
            <dd className="break-keep">{value}</dd>
          </div>
        ))}
      </dl>
      {note !== "" && <p className="mt-3 text-caption text-secondary">{note}</p>}
    </Section>
  );
}
