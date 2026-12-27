import Link from "next/link";

import { DISABLED_BUTTON, SECONDARY_BUTTON } from "@/components/ui/button";
import { PendingMark } from "@/components/ui/PendingMark";
import { type Conditions, findHref, lastPage, withPage } from "@/find/conditions";

/**
 * 이전, 다음과 "1 / 54" (web-design.md 4장 "와이어프레임"). 번호는 누르기에 작아 두지 않는다.
 * 페이지를 넘기는 것은 기록에 쌓는다: 뒤로 가면 앞의 페이지다.
 */
export function Pager({
  conditions,
  page,
  count,
  pageSize,
}: {
  conditions: Conditions;
  /** 지금의 페이지. 응답의 `page`다. */
  page: number;
  count: number;
  pageSize: number;
}) {
  const last = lastPage(count, pageSize);
  return (
    <nav aria-label="페이지" className="mt-5 flex items-center justify-between">
      {page > 1 ? (
        <Link href={findHref(withPage(conditions, page - 1))} className={SECONDARY_BUTTON}>
          이전
          <PendingMark scope="list" />
        </Link>
      ) : (
        <span aria-disabled="true" className={DISABLED_BUTTON}>
          이전
        </span>
      )}
      <span className="text-caption text-secondary">
        {page.toLocaleString("ko-KR")} / {last.toLocaleString("ko-KR")}
      </span>
      {page < last ? (
        <Link href={findHref(withPage(conditions, page + 1))} className={SECONDARY_BUTTON}>
          다음
          <PendingMark scope="list" />
        </Link>
      ) : (
        <span aria-disabled="true" className={DISABLED_BUTTON}>
          다음
        </span>
      )}
    </nav>
  );
}
