import type { ReactNode } from "react";

/**
 * 글 옆의 작은 표시: 고른 칸의 "지금". 테두리만 있고 각지다: 누르는 것이 아니다.
 * 목록의 이용 제한도 이것이었다가 자물쇠 아이콘이 됐다 (web-design.md 7장 "충전소 한 줄").
 * 살구 바탕은 고장에만 쓰므로 여기에 쓰지 않는다.
 */
export function Tag({ children }: { children: ReactNode }) {
  return (
    <span className="border border-strong px-1 align-middle text-micro font-bold whitespace-nowrap">
      {children}
    </span>
  );
}
