import { Lock } from "lucide-react";

import type { components } from "@/api/schema";
import { ICON_SLOT, ICON_SMALL } from "@/components/ui/icon";
import { facts } from "@/station/facts";
import type { PatternView } from "@/station/pattern";

type Detail = components["schemas"]["StationDetail"];

/**
 * 상세의 머리: 이름, 주소, 갈 수 있는 곳인가 (web-design.md 4장 "와이어프레임").
 * 갈 수 있는 곳인가가 결론보다 먼저다. 이용이 제한된 곳은 그 내용을 테두리 상자로 말한다.
 * 상자의 문장은 API가 준 것이다 (`restriction.text`): 운영기관이 쓴 글(`restriction_detail`)은
 * 말투가 제각각이라 그리지 않는다 (web-design.md 7장 "이용 제한의 문장").
 */
export function StationHead({ detail, view }: { detail: Detail; view: PatternView }) {
  // 타입에는 언제나 있지만, 이 값이 생기기 전의 backend(배포 전의 운영)를 보고 띄우면 없다
  const restriction = (detail.restriction as Detail["restriction"] | undefined) ?? null;
  const line = facts(detail, view).join(", ");
  return (
    // 맨 윗줄(뒤로, 길찾기, 공유)과 붙지 않게 띄운다
    <header className="mt-3">
      {/* 넓은 화면에서만 키운다: 17px일 때는 38px의 결론에 묻혔다. 좁은 화면은 결론이 22px이라 겹친다 */}
      <h1 className="text-heading leading-tight font-bold break-keep md:text-title">
        {detail.name ?? "이름 없는 충전소"}
      </h1>
      {detail.address !== null && (
        <p className="mt-1 text-caption text-secondary">{detail.address}</p>
      )}
      {line !== "" && <p className="text-caption text-secondary">{line}</p>}
      {restriction !== null && (
        // 살구 바탕은 고장에만 쓴다. 제한은 테두리만 있는 상자다 (web-design.md 7장)
        <p className="mt-4 flex items-start gap-3 border border-strong px-4 py-3 text-caption">
          <span className={ICON_SLOT}>
            <Lock aria-hidden className={ICON_SMALL} />
          </span>
          <span>{restriction.text}</span>
        </p>
      )}
    </header>
  );
}
