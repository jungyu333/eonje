import {
  Building2,
  Clock,
  Headset,
  Layers,
  type LucideIcon,
  MapPin,
  SquareParking,
} from "lucide-react";

import type { components } from "@/api/schema";
import { ICON_SLOT, ICON_SMALL } from "@/components/ui/icon";
import { infoRows } from "@/station/facts";

import { Section } from "./Section";

type Detail = components["schemas"]["StationDetail"];

/** 줄의 이름마다의 아이콘. 이름은 화면에 적지 않고 아이콘이 대신한다. 읽어 주는 프로그램은 이름을 읽는다. */
const ICON: Record<string, LucideIcon> = {
  주소: MapPin,
  위치: Layers,
  이용시간: Clock,
  주차: SquareParking,
  시설: Building2,
  운영: Headset,
};

/**
 * 기본 정보 (web-design.md 7장 "상세와 찾기의 부품"): 아이콘과 값의 두 칸. 줄의 이름은 화면에 적지 않는다.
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
      <dl className="grid grid-cols-[max-content_1fr] items-start gap-x-3 gap-y-3 text-caption">
        {rows.map(([name, value]) => {
          const Icon = ICON[name];
          return (
            <div key={name} className="contents">
              <dt className={`${ICON_SLOT} text-tertiary`}>
                {Icon !== undefined && <Icon aria-hidden className={ICON_SMALL} />}
                <span className="sr-only">{name}</span>
              </dt>
              <dd className="break-keep">{value}</dd>
            </div>
          );
        })}
      </dl>
      {note !== "" && <p className="mt-3 text-caption text-secondary">{note}</p>}
    </Section>
  );
}
