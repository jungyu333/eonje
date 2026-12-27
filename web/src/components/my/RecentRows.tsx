import { History } from "lucide-react";
import Link from "next/link";

import { ICON_SLOT, ICON_SMALL } from "@/components/ui/icon";
import { PENDING_SELF } from "@/components/ui/pending";
import { PendingMark } from "@/components/ui/PendingMark";
import type { Recent } from "@/recents/recents";

/**
 * 최근 본 충전소의 줄들 (web-design.md 7장 "상세와 찾기의 부품"). 줄 전체가 상세로 가는 링크다.
 * 찾기의 줄과 달리 한마디와 하루 띠가 없다: 브라우저에 있는 것은 이름과 주소뿐이다.
 */
export function RecentRows({ recents }: { recents: readonly Recent[] }) {
  return (
    <ul>
      {recents.map((recent) => (
        <li key={recent.id}>
          <Link
            href={`/stations/${encodeURIComponent(recent.id)}`}
            className={`group flex items-start gap-3 border-b py-3 ${PENDING_SELF}`}
          >
            <PendingMark />
            <span className={`${ICON_SLOT} text-tertiary`}>
              <History aria-hidden className={ICON_SMALL} />
            </span>
            <span className="min-w-0">
              <span className="block font-bold break-keep group-hover:underline">
                {recent.name ?? "이름 없는 충전소"}
              </span>
              {recent.address !== null && (
                <span className="block text-caption text-secondary">{recent.address}</span>
              )}
            </span>
          </Link>
        </li>
      ))}
    </ul>
  );
}
