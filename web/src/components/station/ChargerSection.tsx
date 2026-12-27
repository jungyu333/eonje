import { TriangleAlert, Zap } from "lucide-react";

import type { components } from "@/api/schema";
import { ICON_SLOT, ICON_SMALL } from "@/components/ui/icon";
import { chargerGroups, groupLabel } from "@/station/chargers";

import { Section } from "./Section";

type Detail = components["schemas"]["StationDetail"];

/**
 * 충전기 구역 (web-design.md 7장 "충전기"): 종류와 출력마다 한 줄이고, 고장으로 보이는 것이 있으면
 * 살구 바탕의 한 줄이 붙는다. 충전기의 지금 상태(비어 있음, 사용 중)는 보여 주지 않는다.
 * 충전기가 없는 충전소에는 이 구역이 없다.
 */
export function ChargerSection({ detail }: { detail: Detail }) {
  const total = detail.charger_count.total;
  if (total === 0) {
    return null;
  }
  return (
    <Section title={`충전기 ${total}대`}>
      <ul>
        {chargerGroups(detail.chargers).map((group) => (
          <li
            key={`${group.speed}-${group.outputKw}`}
            className="flex items-start gap-3 border-b py-3 last:border-b-0"
          >
            <span className={`${ICON_SLOT} text-tertiary`}>
              <Zap aria-hidden className={ICON_SMALL} />
            </span>
            <span>{groupLabel(group)}</span>
          </li>
        ))}
      </ul>
      {detail.abnormal_count > 0 && (
        <p className="mt-3 flex items-start gap-3 bg-danger px-4 py-3 font-bold">
          <span className={ICON_SLOT}>
            <TriangleAlert aria-hidden className={ICON_SMALL} />
          </span>
          <span>
            {detail.abnormal_count >= total
              ? "모두 고장이에요"
              : `${detail.abnormal_count}대는 고장이에요`}
          </span>
        </p>
      )}
    </Section>
  );
}
