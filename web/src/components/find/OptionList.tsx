import Link from "next/link";

import type { components } from "@/api/schema";
import { PENDING_SELF } from "@/components/ui/pending";
import { PendingMark } from "@/components/ui/PendingMark";

export type Option = components["schemas"]["CodeCount"];

/**
 * 고를 것의 목록: 지역이나 시설 (design.md 9장 "찾기 화면"). 줄마다 이름과 충전소 수이고 링크다.
 * 이름이 없는 선택지(`label`이 `null`)는 넣지 않는다: 코드를 보여도 뜻을 알 수 없다.
 * 누른 줄은 답이 올 때까지 흐려진다. 목록을 닫는 것은 이 부품의 일이 아니다: 주소가 바뀌면 부르는 쪽이 닫는다.
 */
export function OptionList({
  label,
  options,
  selected,
  hrefOf,
  replace = true,
  topLine = true,
}: {
  /** 목록의 이름. 읽어 주는 프로그램이 읽는다. */
  label: string;
  options: readonly Option[];
  /** 지금 고른 코드들. */
  selected: readonly string[];
  /** 그 줄을 눌렀을 때 갈 주소. 고른 줄이면 그 조건을 뺀 주소다. */
  hrefOf: (code: string, on: boolean) => string;
  /**
   * 기록에 쌓지 않는가. 필터로 쓸 때는 쌓지 않는다 (web-design.md 4장 "화면 사이의 이동").
   * 첫 화면의 "동네로 찾기"는 쌓는다: 뒤로 가면 첫 화면이다.
   */
  replace?: boolean;
  /** 맨 위의 짙은 선. 필터 줄 아래에서는 긋고, 둥근 상자 아래(동네로 찾기)에서는 긋지 않는다. */
  topLine?: boolean;
}) {
  const named = options.filter((option) => option.label !== null);
  return (
    <ul
      aria-label={label}
      className={`grid grid-cols-2 md:grid-cols-3 ${topLine ? "border-t border-strong" : ""}`}
    >
      {named.map((option) => {
        const on = selected.includes(option.code);
        return (
          <li key={option.code}>
            <Link
              href={hrefOf(option.code, on)}
              replace={replace}
              scroll={!replace}
              aria-current={on ? "true" : undefined}
              className={`flex min-h-touch items-center justify-between gap-2 border-b px-2 hover:bg-subtle aria-[current=true]:font-bold aria-[current=true]:text-main ${PENDING_SELF}`}
            >
              <PendingMark scope="list" />
              <span className="break-keep">{option.label}</span>
              <span className="text-caption text-tertiary">
                {option.station_count.toLocaleString("ko-KR")}곳
              </span>
            </Link>
          </li>
        );
      })}
    </ul>
  );
}
