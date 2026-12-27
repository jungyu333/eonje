import type { ReactNode } from "react";

/**
 * 상세의 한 구역 (web-design.md 4장 "시안"): 위에 가는 선이 있고 제목이 있다.
 * 제목이 없는 구역도 있다 (맨 아래의 "이 동네의 다른 충전소").
 */
export function Section({ title, children }: { title?: ReactNode; children: ReactNode }) {
  return (
    <section className="mt-4 border-t pt-4 md:mt-5 md:pt-5">
      {title !== undefined && (
        <h2 className="mb-3 flex items-center gap-2 text-heading font-heavy">{title}</h2>
      )}
      {children}
    </section>
  );
}
