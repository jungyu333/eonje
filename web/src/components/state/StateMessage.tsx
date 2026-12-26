import type { ReactNode } from "react";

/**
 * 내용 대신 보여 주는 말: 오류, 없는 주소 (web-design.md 4장 "막힌 곳과 나가는 길").
 * 무슨 일인지 한 문장, 덧붙이는 한 줄, 나가는 길(단추나 링크)이다. 틀(헤더, 탭) 안에 그려진다.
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
      <h1 className="text-display-sm leading-tight font-heavy tracking-snug break-keep md:text-display md:tracking-tight">
        {title}
      </h1>
      <p className="mt-1 mb-4 text-secondary">{description}</p>
      <div className="flex flex-wrap gap-2">{children}</div>
    </div>
  );
}
