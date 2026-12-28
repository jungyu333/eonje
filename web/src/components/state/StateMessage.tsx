import type { ReactNode } from "react";

/**
 * 화면 안의 한 구역이 비었을 때 보여 주는 말: 찾은 것이 없다, 끝을 넘은 페이지, 최근 본 충전소가 없다
 * (web-design.md 4장 "막힌 곳과 나가는 길"). 무슨 일인지 한 문장, 덧붙이는 한 줄, 나가는 길이다.
 * 화면 전체가 막힌 곳(오류, 없는 주소, 없는 충전소)은 `BlockedScreen`이 그린다.
 * 제목은 언제나 `h2`다: 쓰는 화면마다 화면의 이름(`h1`)이 따로 있다.
 */
export function StateMessage({
  title,
  description,
  children,
}: {
  title: string;
  description: string;
  /** 나가는 길. 으뜸 단추 하나를 넣는다 (PRIMARY_BUTTON). */
  children: ReactNode;
}) {
  return (
    <div>
      <h2 className="text-display-sm leading-tight font-heavy tracking-snug break-keep md:text-display md:tracking-tight">
        {title}
      </h2>
      <p className="mt-1 mb-4 text-secondary">{description}</p>
      <div className="flex flex-wrap gap-2">{children}</div>
    </div>
  );
}
