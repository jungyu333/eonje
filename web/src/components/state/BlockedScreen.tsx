import type { LucideIcon } from "lucide-react";
import type { ReactNode } from "react";

/**
 * 막힌 화면: 화면 전체가 내용 대신 말 하나가 되는 곳 (web-design.md 7장 "막힌 화면").
 * 오류, 없는 주소, 없는 충전소가 쓴다. 내용 자리의 가운데에 세로로 놓이고 틀(헤더, 탭)은 남는다.
 * 화면 안의 한 구역이 비는 것(찾은 것이 없다)은 `StateMessage`다: 그쪽은 제자리에 왼쪽으로 남는다.
 */
export function BlockedScreen({
  icon: Icon,
  title,
  description,
  children,
}: {
  /** 무슨 일인지를 그린 아이콘. 꾸밈이라 읽어 주지 않는다. */
  icon: LucideIcon;
  title: string;
  description: string;
  /** 나가는 길. 알약이 아니라 글자다 (`BLOCKED_ACTION`, 둘째부터 `BLOCKED_ACTION_QUIET`). */
  children: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center pt-7 text-center">
      {/* 살구를 쓰지 않는다: 살구는 충전기의 고장이다 */}
      <Icon aria-hidden className="mb-4 size-icon-lg text-tertiary" />
      <h1 className="text-heading leading-tight font-bold break-keep md:text-title">{title}</h1>
      <p className="mt-1 mb-3 text-caption text-secondary">{description}</p>
      {/* 누르는 것끼리는 8px 이상 떨어진다 (web-design.md 6장 `size-touch`) */}
      <div className="flex flex-col items-center gap-2">{children}</div>
    </div>
  );
}
